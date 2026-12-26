//! Typed text, read back from its field, as on macOS: `observed.typed_match`
//! says "match" or "mismatch", never the text or the field's value. Nothing
//! is said when the field cannot be read: the brain records the step as
//! unchecked, not as failed.

use crate::privacy::{AxNode, TargetBinding};
use crate::protocol::AxElement;

/// Backends cut field values, none shorter than this many characters: in a
/// value this long, text that is not found may be past the cut.
pub const MAX_VALUE_CHARS: usize = 200;

/// The value of the plain text field of `binding` that `field` names, or of
/// the one with keyboard focus. None when there is no such field, more than
/// one, or no value. Never a password field nor another process's node.
pub fn field_value<'a>(roots: &'a [AxNode], binding: TargetBinding, field: Option<&AxElement>) -> Option<&'a str> {
    fn walk<'a>(n: &'a AxNode, binding: TargetBinding, field: Option<&AxElement>, out: &mut Vec<&'a AxNode>) {
        if n.owner != Some(binding) || n.secure {
            return; // the whole subtree
        }
        let wanted = match field {
            Some(f) => {
                (&n.role, &n.title, &n.label, &n.id) == (&f.role, &f.title, &f.label, &f.id)
                    && (n.rect[0] - f.x).abs() <= 1
                    && (n.rect[1] - f.y).abs() <= 1
            }
            None => n.focused,
        };
        if wanted && matches!(n.role.as_str(), "field" | "combobox") {
            out.push(n);
        }
        for c in &n.children {
            walk(c, binding, field, out);
        }
    }
    let mut found = Vec::new();
    for r in roots {
        walk(r, binding, field, &mut found);
    }
    match found[..] {
        [n] => n.value.as_deref(),
        _ => None,
    }
}

/// Line breaks and no-break spaces as editors change them.
fn normalize(s: &str) -> String {
    s.replace("\r\n", "\n").replace('\r', "\n").replace('\u{a0}', " ")
}

/// "match" when `value` holds `text`, "mismatch" when it was read in full and
/// does not. None when that is not known: nothing visible was typed, the
/// value may be cut or holds embedded objects AT-SPI does not spell out
/// (U+FFFC), or the text has Tab or Return in it, which leave or submit
/// the field.
pub fn typed_match(text: &str, value: &str) -> Option<&'static str> {
    let (want, value) = (normalize(text.trim()), normalize(value));
    if want.is_empty() {
        return None;
    }
    if value.contains(&want) {
        return Some("match");
    }
    let unsure =
        value.chars().count() >= MAX_VALUE_CHARS || value.contains('\u{fffc}') || text.contains(char::is_control);
    (!unsure).then_some("mismatch")
}

#[cfg(test)]
mod tests {
    use super::*;

    const APP: TargetBinding = TargetBinding { pid: 1, start_time: 2 };

    fn field(title: &str, value: Option<&str>, focused: bool) -> AxNode {
        AxNode {
            role: "field".into(),
            title: Some(title.into()),
            label: None,
            placeholder: None,
            id: None,
            value: value.map(Into::into),
            enabled: true,
            secure: false,
            focused,
            owner: Some(APP),
            rect: [10, 10, 100, 20],
            dialog: false,
            children: Vec::new(),
            ..Default::default()
        }
    }

    #[test]
    fn typed_text_matches_only_when_the_field_holds_it() {
        assert_eq!(typed_match("hello", "say hello"), Some("match"));
        assert_eq!(typed_match(" hello\n", "hello"), Some("match"));
        assert_eq!(typed_match("a\nb c", "a\r\nb\u{a0}c"), Some("match"));
        assert_eq!(typed_match("hello", "hell"), Some("mismatch"));
        assert_eq!(typed_match("hello", ""), Some("mismatch"));
    }

    #[test]
    fn what_cannot_be_known_is_unverified_not_a_mismatch() {
        assert_eq!(typed_match(" \n", "x"), None);
        assert_eq!(typed_match("hello", &"x".repeat(MAX_VALUE_CHARS)), None);
        assert_eq!(typed_match("hello", "\u{fffc}"), None);
        assert_eq!(typed_match("query\n", ""), None, "Return submitted it");
        assert_eq!(typed_match("user\tnext", "next"), None, "Tab left the field");
    }

    #[test]
    fn reads_the_focused_or_named_field_never_a_password_or_another_app() {
        let roots = [field("A", Some("a"), false), field("B", Some("b"), true)];
        assert_eq!(field_value(&roots, APP, None), Some("b"));
        let a = AxElement {
            role: "field".into(),
            title: Some("A".into()),
            x: 11,
            y: 10,
            ..Default::default()
        };
        assert_eq!(field_value(&roots, APP, Some(&a)), Some("a"));
        let one = |change: fn(&mut AxNode)| {
            let mut n = field("B", Some("b"), true);
            change(&mut n);
            field_value(&[n], APP, None).map(str::to_string)
        };
        assert_eq!(one(|_| {}), Some("b".into()));
        assert_eq!(one(|n| n.secure = true), None);
        assert_eq!(one(|n| n.owner = Some(TargetBinding { pid: 9, start_time: 2 })), None);
        assert_eq!(one(|n| n.role = "terminal".into()), None);
        assert_eq!(one(|n| n.focused = false), None);
        assert_eq!(one(|n| n.value = None), None);
        let two = [field("A", Some("a"), true), field("B", Some("b"), true)];
        assert_eq!(field_value(&two, APP, None), None, "which one is not known");
    }
}
