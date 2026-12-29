# Patches carried on top of upstream

This branch (`privacy`) is upstream `main` plus the commits below, one per
patch, in this order. `main` in this fork mirrors upstream and is never
committed to. Each week: `git fetch upstream && git rebase upstream/main`
on this branch, run the checks, push.

Since 2026-12-25 upstream comes in as a merge instead (`git merge
upstream/main` on a branch of `privacy`, merged with a merge commit): the
branch is published, so its history is not rewritten. A patch upstream has
taken over is then removed by resolving to upstream's version, not by
dropping a commit. Last merged: upstream 97f98bf.

When upstream merges the work a patch ports or overlaps, drop that commit
in the rebase (`git rebase -i`, or `git rebase --onto`).

| # | Commit subject | Why | Upstream | Drop when |
|---|---|---|---|---|
| 1 | Labels for private values in the accessibility text | Emails, phones, cards, IBANs, keys reach models as `[EMAIL_1]` labels (`redact_screen`) | PR #2119 (open), ported as is | upstream merges #2119 |
| 2 | redact_screen: Japanese phone numbers, 〒 postal codes and dates of birth | Japanese mobile, landline, +81 numbers; 〒 postal codes; dates next to 生年月日, date of birth, 생년월일; POSTAL and DOB may be typed back | builds on #2119 | upstream covers these formats (rebase onto it otherwise) |
| 3 | local_only | A task, session or config option under which every hosted planner, decider, pointer, grounder, STT or Live model is refused with an error. A local planner with no decider named gets the offline checker. Ollama's cloud tags are refused by upstream's own check Model server connections opened ahead (upstream) go only to the checker a task would ask: none for a planner on this computer with no decider named. | idea of PR #1247 / issue #1220 | upstream adds an equivalent strict mode |
| 4 | mask_personal_fields | Text fields named 氏名, 住所, 電話, メール, 生年月日, name, email, phone, 이름, 주소 ... are blacked out of frames like password fields and their values never reported (on by default) | extends SecureFieldMask; Windows side is #1457 | upstream masks fields by name |
| 5 | local_networks | A model server on your own network (RFC 1918, link-local, IPv6 ULA) counts as local and may use plain http, with a one-time note; names must resolve only to such addresses; no redirects. The app's "only your voice leaves this Mac" (upstream's `screen_local`) is still for loopback servers only: with a server on the network, frames do leave the Mac | none | upstream treats LAN servers as local |
| 6 | Privacy routing | Gate 1: steps whose screen shows personal information go to `privacy_route` (a local planner). Gate 2: everything sent to the usual planner and decider is masked, whatever gate 1 said The wait for a screen that is not ready (upstream) asks no model while routing is on: it looks at frames gate 1 has not seen. | none | upstream adds per-step routing |
| 7 | allowed_hosts | Act only on web sites matching host patterns (`*` = one label); the macOS client reports the browser page's host | none | upstream adds a site allow list |
| 8 | Unacknowledged action is unknown | Upstream has it since 6a7010a, and its version is used. Kept here: a line with no answer counts as an action that ran (the "only drew" check, the text typed so far), and the task stops with its own reason, not "failed or denied" | merged upstream | upstream stops with that reason too |
| 9 | Check the target before a consequential line | Ported as is. A payment or signature that always asks (upstream 296e5fd) is not refused on a mismatch: it asks and says so; a credentials line never reaches the decider. A text field's label names someone only with a word like "message" or "to" | PR #1418 (open), issue #131 | upstream merges #1418 |
| 10 | Never-touch apps | Ported as is (macOS app setting) | PR #266 (draft), issue #150 | upstream merges #266 |
| 11 | Verified outcomes and run receipts | Step acknowledgements, typed-text read-back, states done / needs_human / unknown / failed, a JSON receipt per task with masked thumbnails for consequential steps | idea of issue #144; related #1297, #96 | upstream adds receipts and verified states |
| 12 | log_redacted | Run logs without typed text, prompts, replies or screen text (on by default); runs after upstream's typed_text scrub, which holds with it off too | none | upstream redacts run logs |
| 13 | Personal information in Korean, English and Japanese | Values: Korean registration numbers, phones (010, 02, +82), 우편번호, 여권, 운전면허, 계좌; US SSN, phones, ZIP, passport, DOB formats; My Number, 運転免許, パスポート, 口座, 学籍番号; E.164. New labels `[ID_n]`, `[ACCOUNT_n]` (never typed back). Field labels: 성명, 주민등록번호, 계좌 ..., DOB, SSN, city ..., マイナンバー, 性別, セイ ... (short ones as whole words). Ambiguous numbers need a cue | extends patches 2, 4 and 6 | upstream detects these |
| 14 | MCP receipts_dir | `freefall_run_task` names the folder for that task's receipt and thumbnails (absolute, inside home or temp, owned by the user, created 0700; never pruned), in place of `FREEFALL_RECEIPTS_DIR`, which the app's brain does not see | none | upstream adds receipts |
| 15 | allowed_hosts refusals say why | A step refused by allowed_hosts carries its reason (`allowed_hosts: evil.com is not in allowed_hosts`) in the step and its receipt record, so the run's reason names the host too | extends patches 7, 11 | upstream adds both |
| 16 | freefall_status | MCP tool: `app_attached`, `mode`, `brain_version` and `privacy` (privacy_route, local_only, allowed_hosts_count, mask_personal_fields, redact_screen, log_redacted); no keys, tokens or host patterns | none | upstream adds a status tool |
| 17 | No app, no simulated done | Without the app attached, MCP `run_task` in any mode but an explicit `dry-run` returns `final_state: "failed"`, reason `app not attached`, and starts nothing (it used to simulate the steps and report done) | none | upstream refuses unattached runs |
| 18 | local_only_keys | Key combos (a browser extension's shortcut that fills personal fields, say) pressed only when the turn's planner is local: gate 1 routed it local or the run is `local_only`. A hosted turn's press is refused (step ack `refused`, reason `local_only_keys: ...`, run stops); spellings, held modifiers and typed letters under held modifiers count. Hints reach local turns only; a hosted turn reads earlier presses as a placeholder. `freefall_status` adds `local_only_keys_count` | extends patches 3, 6, 11, 16 | upstream adds per-key local-only rules |
| 19 | Addresses without labels, and known_values | `find` (gate 1, gate 2, redact_screen) adds ADDRESS: Japanese (prefecture, 市区町村, then 1-2-3 / 一丁目2番3号 / 10番地; without a prefecture only with 丁目) and Korean (도, 특별시, 광역시 or 서울 ..., then 시군구, then 동/읍/면/리/로/길 and 152 / 178-1 / 1408번지) street addresses with no field label; a prefecture or city alone does not count. KNOWN: the user's own names, addresses and numbers matched by salted hash (`known_values`, spec below), never by the value. Neither is typed back by label. `freefall_status` adds `known_values_count` | extends patches 1, 2, 6, 13, 16 | upstream detects addresses and the user's own values |
| 20 | Live mode never handles personal information | Live models are hosted, so a frame where gate 1 finds personal information (or, with `local_only` or `privacy_route` set, a frame with no element table to check) is never sent: the model gets one black frame and a note, the user a message, and `act`, `find`, `check` and `draw` are refused with a pointer to `task delegate` (the planner, which is routed). An `act` that types a personal value is refused on any screen. Both checks use the configured `known_values` (patch 19), so the user's own names and addresses count too; Live has no task, so only the config entries apply, not a task's MCP `known_values`. A delegated task's closing note reaches the Live model with labels in place of values. The Live bench summary adds `frames_withheld` | extends patches 3, 6, 19 | upstream adds personal-data protection to Live mode |
| 21 | run_task checks its arguments before starting the screen capture | MCP `run_task` checks `provider`, `decider` and the arguments patches 3, 6, 7, 14, 18, 19 add before it starts the screen capture: a refused call starts nothing, and one refused later (local_only, a missing key) stops the capture it started (upstream starts the capture, then refuses a provider or decider outside the allow list and leaves the capture running) In a task list (upstream) every task keeps these arguments, `local_only` and `allowed_hosts` among them. | none | upstream checks run_task arguments before starting the capture |
| 22 | Onboarding test expects the control permission's name on this macOS | The VoiceOver test looked for "Accessibility: " on the permissions screen, which macOS 27.3 and later names "System & App Protection Override" (`ControlPermission.name()`), so it failed on those Macs. Upstream has its own fix since 97f98bf, and its version is used | merged upstream | gone: nothing of this patch is left |
| 23 | Receipt steps carry the time they ran | Each receipt step has `at`, epoch seconds (same clock as `started` and `finished`) when its event was posted to the OS, so a reader can tell when a key was pressed within a task. Additive: older readers ignore it, and a step with no time has `at` null | none | upstream records a time per step |
| 24 | Japanese and Korean committing buttons ask | With the offline checker the gate asked before 送信する but pressed 予約する, 申し込む, エントリーする, 応募する, 登録する, 確定する. `decide/commits.py` holds the words (booking, applying, entering, registering, confirming, withdrawing, cancelling, paying; 予約, 申込, 応募, 登録, 提出, 退会, 解約, 신청, 예약, 결제 ...) for the gate's name floor and the receipts (`evidence.py`). A control's name asks unless every such word sits in a reading or navigation compound (予約一覧, 応募状況, 登録情報, エントリー方法, 신청 내역); an unknown wording asks. Opening links that may commit (エントリーはこちら, 会員登録) ask. Full and half width, spaces and longer names are read; Return or Space on a focused button, an OK in a dialog that books, and an unnamed press in a task that books (offline checker) ask too. Text fields named with such a word are not pressed | none (own finding) | upstream asks for these words itself |
| 25 | A person's confirmation answer does not count toward the task's time limit | `UserWait` measures the wait for a confirmation answer (app request or terminal prompt) and `max_seconds` (the session timeout and the loop's elapsed check) does not run during it. The wait stays bounded: each prompt keeps its 60 second countdown, and an unanswered one is a denial. The done check's retry (upstream) reads the same extended limit | PR #2089 (open), ported as is | upstream merges #2089 |
| 26 | A small screen change counts as a change | Upstream has it since 3d37d8b (a check of 4x4 pixel cells, a caret left out), and its version is used. Kept here: the comparison baseline moves only on a change, so heartbeat keeps do not erase slow drift | merged upstream | upstream's baseline moves only on a change |
| 27 | Japanese and Korean address bar names | Return in a browser address bar (single-line field) runs without asking when its title or label is Chromium's Japanese or Korean name (アドレス検索バー, 주소창 및 검색창) or the Edge and Safari wording (from product strings, not tested live). Only title and label count, not placeholder, id or help (what a page sets on its own fields), and never inside a dialog; text areas never. A page element labelled exactly so is still not told apart by name alone, as with the English name | issues #2048, #2684, PR #2686 and #2146 (names only; not ported) | upstream recognises these names |
| 28 | Background clicks and scrolls are never reported as done without a visible change | Cause: in Background mode a click goes to the app by AXPress or `postToPid` events and the client answers `ok` once they are posted (`via` ax-press or pid-events); Chrome's web content can ignore both (#2526, #2137, #2673), and `scroll` has only the event path. Now a task whose last acting step is a click or scroll the app acknowledged but after which nothing on screen changed ends `unknown` ("not confirmed"), not `done` (`evidence.outcome`); the brain already tells the model "No visible screen change". Drive: the drawing layer no longer takes clicks Freefall posts itself (a `box` outline under the point dismissed the drawing in place of the click, #2526 part 2) | issues #2526, #2137, #2673 (no upstream fix) | upstream makes background delivery reliable |
| 29 | Plain words with a space, typed after a click, do not ask | `type "山田 太郎"` right after a click that landed on nothing the element table names (a Safari web field) no longer asks "the focused element is unknown". Only on macOS with the front app known and no terminal, for text of plain words (letters, digits, marks, `.,'-` inside) with single half-width spaces, 120 characters at most; Space or Return as keys, line breaks, Tab, option-like or shell-like text, a known target and a click on a named control are checked as before. A click that opens an unlisted button would still take the space; the typed-text read-back catches a field that did not take the text. The exception also holds against upstream's `blind` check (296e5fd); the macOS client still refuses to type into a password field without a yes | issue #2539, PR #1368 (not ported: it checks focus in the client) | upstream verifies focus before typing |
| 30 | Run logs and redaction miss fewer secrets | Later `type` lines, unterminated quotes and escaped values are scrubbed; a key on the 64 KB scan limit is read whole; GitHub, GitLab, AWS, Hugging Face, npm, Stripe, SendGrid and Twilio keys | PR #2922, #2784, #2742 (open), ported as is | upstream merges them |
| 31 | Private mode masks a target password manager fully | Upstream has it since 98c9b94, and its version (the same rule) is used | merged upstream | gone: nothing of this patch is left |
| 32 | The Dock's full-screen window does not block Drive clicks | Upstream has its own fix since 97ea463 (the Dock's display-covering window is replaced by its visible bar), and its version is used | merged upstream | gone: nothing of this patch is left |
| 33 | Three macOS crashes | Command box growing (#2672) and talk key release (#2285): upstream's own fixes since 97ea463 are used. Background input to Freefall itself (#2488) stays: it is also refused at the element and the focus a line lands on | PR #2491 (open), ported as is | upstream merges #2491 |
| 34 | Mixed-script and camelCase names ask | `Pay하기`, `Sendする`, `sendButton`, `apiKey`; PIN and account number fields in Korean and Japanese always ask. Brands such as SendGrid do not | issue #2252, PR #1892 (open) for the CJK part | upstream reads both |
| 35 | Confirmations show control characters | `\r`, escape and direction characters are written out in the terminal question and the app's pill | issue #2301 | upstream fixes #2301 |
| 36 | Talk shortcut stays off ⌃Space | Upstream fixes #1774 since 97ea463, and its version is used | merged upstream | gone: nothing of this patch is left |
| 37 | run_task's mode is per task; idle local capture stops | The session's own mode comes back when the task ends. A capture started for MCP without the app stops after 60 idle seconds, and each frame's memory is freed | issue #2268; PR #2080 (open) | upstream fixes both |
| 38 | The Stopped pill says how to go on | "Stopped. Talk or type a new request." | PR #2360 (open), ported as is | upstream merges #2360 |
| 39 | Text on screen is read when an app exposes few controls | On this computer, with the user's own languages; the first load runs in the background. Recognized text is checked like accessibility text, but a screen with nothing else still counts as not checked (gate 1) | PR #611 (open), joined with never touch | upstream merges #611 |
| 40 | Saved logins | `fill login "name"`: always confirmed, then Touch ID or the Mac password. The site comes from the page's own URL, checked again before each field; the app's signature is verified; works in an app built on this Mac; the mask follows the filled fields | PR #646 and #648 (open), changed as listed | upstream merges both with these checks |
| 41 | ⇧ twice opens Settings | From any app; Shift held for typing or a shortcut does not count | this fork | upstream adds a way back to Settings |
| 42 | Background scroll moves the page | Scroll bar or `AXScrollToVisible` first, then the wheel; a step that moved nothing is left to the wheel | PR #2746 (open), changed as listed | upstream merges #2746 |
| 43 | Each action is checked for progress | The same clicks on the same-looking screen stop at the third time, also with other turns in between; a scroll that moves nothing is reported; a slow app is not pressed twice Upstream's guards for the app search opened every turn and for an address opened again within 30 s apply too. | this fork; ideas from PR #1723, #2607, #2847 | upstream merges those and catches clicks that take turns |
| issue #2 | Loops on a drifting screen stop | The same clicks stop at the fifth time when the screen differs only where it kept changing on its own (a clock, a banner); a change near the click, or anywhere else, is still progress. A turn whose only click the client refused because the place had just changed (`stale_target`) is not counted: nothing was sent | this fork | upstream stops such loops |
| issue #5 | Typed text is checked on Windows and Linux | The Rust clients send `observed.typed_match` like the macOS app: "match" or "mismatch", nothing when the field cannot be read; never a password field, never the text | this fork | upstream's Rust clients read typed text back |
| issue #3 | A dead click is retried by element | A repeated left click that still changed nothing is sent once as `press #N` when exactly one button-like element is under the point; gated again, dropped if the first click answers late | this fork | upstream does the same |
| issue #4 | Short Japanese labels are read next to Korean ones | macOS reads only one of Korean and Japanese/Chinese per request, the first in the list. A user of both gets a second request; where both read the same place the more confident one stays, and on a tie the one without lone Korean letters or symbols (issue #19). About 70 ms more per frame, for those users only | this fork | macOS reads both in one request |
| issue #12 | CI on this branch | `ci.yml` also runs on a push to `privacy`; pull requests were already covered, but one that conflicts with its base gets no run Upstream's pull request check (`pr-quality.yml`: comments on, labels and closes) runs in upstream's repository only | this fork only | never: upstream has no `privacy` branch |
| issue #18 | Receipts say what the loop guard saw per click | A click's receipt step has `click`: which repeat it is, how many earlier ones had the same screen (with and without self-moving areas), number of self-moving squares and whether the click was near one, role from a fixed list, sent / warned / stopped, and why it was or was not turned into `press #N`. Counts and fixed words only; clicks and warnings are unchanged | this fork | upstream records the same |
| issue #17 | The local model is loaded before the first request | When the talk keys go down or Freefall comes to the front (its command box), Ollama on this computer or its network is asked to load the planner's model (else `privacy_route`'s): the model's name only, at most once in 4 minutes, never during a task. It unloads after Ollama's own idle time (5 minutes by default). With a target app Freefall coming to the front is not reported, so only the talk keys count | this fork | upstream preloads local models |
| issue #22 | A Drive click is not judged by the app in front | With a never-touch app in front, a Drive click where no window was found (the bare desktop) was refused. The windows under the point still decide (patch 10) | this fork | patch 10 is dropped |
| issue #15 | Supervised mode | `freefall mcp --supervised [EXECUTOR]`: the client only directs a local model. Four tools; every reply is built from fixed words and numbers, plus the executor's closing words after masking (patterns, known_values, and everything the executor read on the screen or typed, as salted hashes). Parts of 4 letters, longer words around one, reversed and split forms count too; numbers of 3 digits or more never go out. No text at all when the screen was not read in full (whole-screen capture, under 10 elements, recognized text, a text at the client's 120 character cap, a table of another moment, a page too large or too slow to read, a client that does not advertise `ax.truncated`: older Mac apps, and the Windows and Linux clients), a password is mentioned or masking fails, so on pages with long texts there is mostly none. Confirmations stay on, and a press on a control with no name asks too (one whose name does not say that it sends or deletes can still run without asking); memory, app notes and earlier tasks stay out of the executor's prompt. Ollama's cloud models are refused as executor. Not caught: a value worded differently (translated, transliterated, a nickname, digits as words) or given in pieces of 1 to 3 letters; text the app does not list (in a picture, partly scrolled off, shown for a moment). The client can also learn whether something it names is on the screen, and the executor can type what it saw into another page: set `allowed_hosts` Numbered steps in an instruction stay one task, never a task list; a request typed in the app meanwhile is refused as busy, not queued. | this fork | upstream adds a mode where the client cannot see the screen |
| issue #16 | Questions to the supervisor | Supervised mode only: `ask "question"` waits in the task's status, masked like the closing words, for `freefall_answer` (a fifth tool); the same task goes on. Not sent while a key or the mouse button is held. 3 questions a task, 120 seconds each, outside the time limit; no answer is needs_human (`no_answer`). The answer is a line in the executor's context, never a command or a confirmation | this fork | upstream adds such a channel |
| issue #31 | A small local planner loops, forgets and guesses less | The same click written again in one reply, with nothing or only waits between, ends the reply: the copy and the lines after it do not run, and the turn guards (patch 43) count one click. Past lines name their element in upstream's wording (since 97f98bf, `#2 row "Ben" was pressed (ok)`), here as the planner's own list showed it: labels for private values, 60 characters, untrusted. The gate reads the plain line, and with `privacy_route` a hosted turn gets no name from a turn planned on this computer. The date line is upstream's `now_line` since 97f98bf (it gives the time too); the fork's own date line is gone | upstream PRs 3019, 2857, 2783 (open), changed as listed | upstream ends a copied click as early, masks the names and gives the date |
| issue #30 | History keeps no typed text; replies are read in their own language | history.json: upstream's scrubber is used since 97f98bf; kept here: unterminated quotes, and text after `write #N`, are saved as lengths too. Speak replies with the Default voice: a line with Hangul or kana gets a Korean or Japanese voice, other lines in another script than the Mac's a voice of their language; decided on this Mac, a chosen voice is kept | upstream PR 2938 (open), as is; PR 2347 (open), changed for Korean and Japanese mixed with English | upstream merges both |
| issue #36 | Rules per kind of UI, and pages to measure them | `brain/ui_rules.py` finds a calendar, a field with suggestions, a dropdown or a form of three or more fields from roles, sizes and values being present, never from words, and tells the planner a short fixed rule while it is on screen (at most 2, 240 characters each; in supervised mode too; not in Guide). No rule is on: the model server was off when this was built, so none is measured yet; candidates are in the script. The gate and the supervisor never see a rule. Click records (issue #18) name the kind. `scripts/bench_ui_rules.py` compares a model with and without the rules on `tests/fixtures/ui_pages` in a headless Chrome | this fork | upstream has tested per-control guidance |
| issue #29 | Mac input after an open, a settled focus, a changed dialog | Keys after `open "Safari"` (a link into the cryptex) reach it (upstream's `pid(of:among:)` since 97f98bf: the process `open` returned, else the first match in the running list), and keys after a link wait for the browser it launches. The focus is reported once more 1.2 s after a command, only from a new read of the same app, so Return stops asking about a focus the brain never got. A numbered control is `stale_target` when the text of its dialog (for lines that answer it) or its list row changed; seconds that count down by the time that passed do not count | upstream PRs 2121 and 2866 (open), as is; ideas of 2546 and 2625 (open), rewritten smaller | upstream merges them |
| issue #45 | Past lines and refusal reasons are masked | Past lines, feedback, notes, task titles, hints and the questions to a checker that is a model get the labels the element list has; pieces of a private value in a refusal become `[private]`. With `privacy_route`, a hosted planner or checker gets only the action and a fixed word (`type #2 (error)`) of a turn planned on this computer, no notes, titles or feedback from it and no zoom into its screen; the end of such a task is told to later tasks as its status only. Run logs (when values are masked) and receipts are labelled too. The gate, the offline checker and the person's confirmation read the real text | this fork | patches 3 and 6 are dropped |
| issue #43 | App tests do not read this Mac's settings | The consent tests read the real `~/.config/freefall/config.toml` and environment (an Ollama address on another computer failed them and stopped the run); `AppState.brainSettings` is replaced in tests, the app reads the same as before. The command box test waits by turns of the main thread, not seconds | this fork | upstream isolates them |
| issue #32 | Throwing work away asks; a search does not | Asks now, with any checker: emptying the trash (휴지통 비우기, ゴミ箱を空にする, Empty Recycle Bin), dropping unsaved work (저장 안 함, 保存しない, 変更を破棄, Don't Save, No under "save changes?", OK under "discard changes?"), OK in a dialog that says it cannot be undone, and typing into Korean and Japanese code fields (인증번호, 認証コード, 보안코드; also with confirmations off). With the offline checker, words of the request ("find the payment email") no longer make these ask: `press #N` on a row, link or tab whose name says what it opens, Search, Back and Home buttons, typing into a search field, Return in a real search field. Any other name, a dialog, a click by position, recognized text, a held key and supervised mode ask as before. Words in `decide/controls.py`. Upstream's trash check (a button named only Empty, Vider or 비우기 beside a bin or in Finder, since 98c9b94) applies too: it reads what is around the button, this one reads more wordings | ideas from upstream PR 2821 and 2805 (open), written anew | upstream merges those and covers Korean and Japanese |
| issue #41 | Local read | Supervised mode: `freefall_run_task` with `read_only` and `local_read` (stdio only) runs no model and sends no input; the macOS app reads the target window's text in full (`ax.read` / `ax.text`, not the table's 150 elements of 120 characters), or `region` [x, y, w, h] of it. The supervisor gets the number of chunks; a process on this computer fetches them with `local_read` on the control socket. In memory only (the last 5 reads), never in an MCP reply, run log or receipt. Password managers, never-touch apps and password fields are not read; what personal fields hold is left out, also where another element shows it again (issue #55). With `allowed_hosts` set, a browser gives only the text inside pages on an allowed site, every page around a frame included; other apps read as before (issue #55). Windows and Linux clients refuse (`client_cannot_read`) | this fork | upstream adds such a channel |
| issue #50 | "Find the payment email" runs without questions | Offline checker only: `open` with an app's name (not a link, path, terminal, script tool or password manager), typing and Return in a browser's own address bar (patch 27's limits), and `press #N` on a list row or cell whose payment word is only the topic of a notice (결제 완료 안내, お支払いのお知らせ, Payment receipt). 결제하기, 今すぐ支払う, "Payment reminder: pay now" and a bare 결제 or Payment ask as rows too. Clicks by position, dialogs, held keys and supervised mode are unchanged | this fork | upstream does the same |
| issue #35 | Filled personal fields are compared on this Mac | `Freefall answers` registers the user's own values as slow salted hashes. The model may write `check fields`; the app compares the form in front and answers one word per kind (name, kana, phone, email, postal, address, birth): match, mismatch, empty or unverified. Masking, the gate and the confirmations do not change. See "check fields" below | this fork | upstream has a check that keeps the values on the Mac |
| issue #57 | Supervised mode is the default | `freefall mcp` alone (also with `--http`) is supervised mode with the app's own model as executor; `--supervised [EXECUTOR]` is unchanged. `--all-tools` gives every tool, as `freefall mcp` alone did before, and is refused together with `--supervised`. A client registered as plain `freefall mcp` loses `freefall_observe`, `freefall_act` and the others until `--all-tools` is added, and with a hosted model in the app its tasks are refused (`executor_not_local`) | this fork | upstream makes a mode where the client cannot see the screen the default |
| issue #58 | Done only with evidence for each requirement | Supervised mode: `freefall_run_task` takes `requirements` (at most 10). The executor writes `met N "text"`; code checks that the text is in the element table it was shown, on a frame after the last action, in one element with every word the requirement has in quotes, and a model then judges that screen (the executor's own when the checker is the offline one). Evidence stays for later pages; a field changed on the same page by a later action drops it, and other text that is gone is asked about at `done`. Open ones send the executor back; else the task ends as `unknown` (`requirements_open`). The supervisor gets met, unmet or unverified for each; the evidence stays out of logs and receipts. Without requirements nothing changes. Not covered: a page that misleads the judging model about a requirement without quotes, an undo seen only on another page, and apps with no element table, which always end as unknown | this fork | upstream checks each part of a task |
| issue #59 | A send with no known result is never repeated by itself | Before a send, submit, Return or link leaves the brain, a small record goes to `<data_dir>/sends/` (task, turn, kind, time and keyed hashes, no text), and it is deleted when the app answers. A record left by a crash, a stop or a lost answer: the task reads `unknown` / `may_have_sent`, also after a restart; the same request starts with a look at the screen; doing it again asks the person, also with confirmations off. Supervised mode: the first repeat ends the step for the supervisor to check (`open_actions` names the kind), then only the person can allow it, never a reworded step or an answer. A record that cannot be written: the person is asked before the send. Kept for `evidence_retention_days`, with receipts off too. Searches and lists of sent things do not count. The CLI closing earlier attempts of the same request (upstream) touches the task list only, never these records. A yes from the screen check rests on the decision model, or on the run's own model when the checker is the offline one | this fork | upstream keeps such a record |
| issue #64 | A new screen passes gate 1 before any checker sees it | With `privacy_route`: the early done check, the check after `done` and the question about "this/that" at the start judge a frame no turn was routed on yet. Gate 1 now looks at it first; one with personal information, or without a table read for it, goes to the local checker instead of the last turn's | this fork | upstream does the same |
| issue #66 | Test lab | `make lab`: some 200 tasks on made-up pages (controls, Japanese flows, mail, sends, confirmations, privacy, attacks, checks for people, input formats) through the real brain, gate, send records and supervised operations, headless, with a script or a local model; disturbances by difficulty, failure kinds decided by code, times and history, `--ablate` to see if a mode is worth it. `scripts/lab*`, `tests/lab`, `docs/test-lab.md`. `scripts/bench_ui_rules.py` shares its page reader. No product code | this fork | |
| issue #68 | Input options: one key at a time, the pointer through the way | macOS app, Settings > Input, both off: `type` as one character per event at a fixed interval (Background to the target app, Drive), not for text that needs an input method; in Drive a straight way in fixed steps before a click, drag or hover. A stop ends either at the next key or step and lets held keys and buttons go. Client only, no protocol change; the Windows and Linux clients do not have them. Pages for the test lab in `tests/fixtures/input_pages` | this fork | upstream adds such options |
| issue #69 | Human-like input: a wobbly way, a slight miss, a varying typing pace | macOS app, Settings > Input, off; Drive only. `type` one character per event at random between half and one and a half times its Typing pace, 85 ms by default (issue #103) (not for text that needs an input method); before a click, drag or hover a curved, slightly shaky way, 6 to 14 ms a step, at most 300 ms a move; about 3 in 10 clicks stop 2 to 5 points off, wait 40 to 120 ms, then move onto the point and press there. A drag's stroke stays straight, the way and the miss stay 2 points inside the display, one `type` pauses at most 15 s in all, and a line whose way or miss crosses a never-touch app is planned again without it. Takes the place of the #68 options where they overlap. In the client's event plan: one line stays one command, so the typed-text check, send records and password-field consent are as without it. Client only, no protocol change; the Windows and Linux clients do not have it | this fork | upstream adds such an option |
| issue #103 | The typing speed is set, a time limit for one key at a time | Human-like input gets its own Typing pace in Settings > Input (85 ms by default, 30 to 200 ms, about a person's; the 30 ms of one key at a time is faster than anyone types); each pause is at random between half and one and a half times it. One key at a time keeps its Between keys interval, fixed. Either way one `type` pauses at most 15 s in all, so a long text is acknowledged within the brain's 30 s wait (before, at 200 ms, 150 characters outlasted it) | this fork | upstream adds such options |
| issue #77 | A checklist for a separate macOS test user | `scripts/check_test_user.sh`, run inside the test user, checks the account, app, brain, grants, config, local model, browsers, input sources, ports, tools, long-run settings and real data, read-only, and says the fix. `docs/test-user.md`: how to make the user and give it a brain it can read | this fork | upstream has its own test-user setup |
| issue #96 | Typing only into a field that is visibly shown | Mac client: `type #N`, `focus #N`/`press #N` on a text field and plain `type` into the focused field fail with `field_not_shown` when the field is hidden, under 4 points, off screen, outside its window, scrolled out or covered at its middle (FieldVisibility). Rust clients: size and inside the window. Brain: a field of which nothing is drawn in the frame asks first, whatever the confirmations setting, also for a plain `type` after a click by coordinates (unseen_field.py); for a blacked-out field the Mac app names in the frame's `undrawn` a black box with nothing under it, never one in a never-touch window or a frame blacked out whole. A planned focus from an earlier table is not judged at its old place. Not covered: a field over other drawn content, a page that hides what is typed | this fork | upstream types wherever the model says |
| issue #93 | Requirement evidence must come from the step | A `met` claim counts only when its element, with that content, and each quoted word of the requirement (the claimed text when it has none) first showed in a screen read after an action of the step. Text there when the step began never counts, also when it went away and came back; a field's or checkbox's name need not be new, its value must. Failing only this gives `unverified`. A new page after an action counts as caused | this fork | upstream has no requirements |
| issue #111 | Evidence when the step's first screen was not read | Only screens read before any action of the step count against a `met` claim; before, an unread first screen made the first screen after an action count as the start, so what it showed stayed `unverified` | this fork | upstream has no requirements |
| issue #71, #83 | The target check reads names, not sentences or button words | Offline target check before a line that asks: a task of one token in Japanese, Chinese or Thai (no spaces) is not a bare name, so such a step is asked, not refused. A pressed button whose words after the first name nobody ("Check the message") leaves only its dialog to compare; one that may name someone ("Pay Priya", "John Smith", any button not all in ASCII, where the name often comes first) is compared whole, as before. Title Case button words ("Attach File") still read as names | this fork | upstream reads names the same way |
| issue #74 | Which field the page refused, and why | Supervised mode: a message that came up during the step and complains about a value (してください, must, 입력해 주세요 and others; `field_errors.py`) is matched to the field it names, or the one it sits beside or under. The status has `field_errors`: the field's label (as written only when the supervisor's step names it, else masked) and a fixed kind (required, width, kana, digits, hyphen, length, format, unknown). Never the message, the typed value, HTML or console logs. Read from the element table, so no client or protocol change. Not found: a message in a picture or a popup the table leaves out, one already shown when the step began, one worded without the cues | this fork | upstream reports field errors |
| issue #73 | Checks that ask for a person | A page or control that asks whether a person is there (I am not a robot, pictures to pick, a one-time code, too many requests, in English, Japanese and Korean; `brain/human_check.py`) is found by fixed phrases in the element table. While one is on screen no line that acts on the page runs (scrolling and waiting do), without a question to the person; the planner is told to tell the person and stop. A task that then ends on a question has the code `human_check` (supervised mode too); one whose planner never told the person ends as that question in fixed words. A page that checks the browser by itself: the planner is told to wait, no reload. "Too many requests": a try after waiting as long as the page says (issue #97). A typed value, a checked box, single words (robot, picture) and words about a check (a reCAPTCHA notice, "rate limits", setting up one-time passwords) do not count. Typing into a one-time code field is refused now, where issue #32 asked. Not found: a check drawn only in a picture, or worded otherwise | this fork | upstream recognizes such checks |
| issue #75 | A page that draws the same elements again | macOS app: a table that reads the same as the last one is still sent as `unchanged`, but its entries now hold the handles of the elements read this time, so `press #N` reaches the element the page made anew (a list or form drawn again) instead of the old one and `stale_target` on every try. The Windows and Linux clients find the element again by role, name and frame and were not affected | this fork | upstream does the same |
| issue #72 | "Open the tab Courses." is planned | With a target app only that app opens (the clients answer `off_target_app` or `open_not_found`), so a request of the form `open <name>` is an instant command there only for a link or the target app's own name in whole words; any other name goes to the model, which can find it on the screen. In Guide it stays instant and refused. Without a target app nothing changes (public #923's rule) | this fork | upstream does the same |
| issue #76 | Task ids are not masked as cards | The brain's task ids (16 digits) skip every number that passes the Luhn check, about one in ten, so masking never turns `#id` into `[CARD_1]` in the prompt, feedback or past lines and `task done ID` can be written. Ids stay numeric, increasing and inside the hub's block | this fork | upstream does the same |
| issue #70 | The supervisor may classify a line that asks only because of the task | Supervised mode, offline checker only: a line that asks only because the step says send, pay, delete or the like (Next, OK, a check box, a menu item, a tab, a dropdown, a row, typing a plain line into an ordinary field) waits up to 5 s for a `classify` question (kind, masked own name, masked step). Only `not_commit` runs it without the person; `commit`, `unsure`, anything else, no answer or a lost supervisor ask the person. Never asked: committing words in the names or dialog (send, submit, pay, buy, order, delete, remove, share, publish, transfer, confirm, finish, accept, agree, approve, reply, forward, upload, request ... in English, Korean, Japanese and Chinese, lookalike letters too), a recipient, a password, code or personal field, typed text with anything private, what the send guard covers, pixels and keys. Logged as `classified` | this fork | upstream gates supervised steps another way |
| issue #70 | Committing words in another spelling stay on the classification floor | A name or dialog with its letters split by punctuation, a "re" in front of a committing word, or transmit, broadcast, destroy or purge asks the person and is never put to the supervisor | this fork | follow-up of the row above |
| issue #87 | A page still loading no longer blocks the supervisor's questions | Supervised mode: before the planner gets a frame whose element table has too few elements to count as read in full (a page still loading), the turn waits up to 3 s for a fuller one. The rule itself is unchanged: once the planner sees a sparse screen, nothing goes to the supervisor for the rest of the step | this fork | upstream adds supervised mode |
| issue #90 | A box only the element table shows | The macOS client (and the lab) reads a frame's element table after its picture, so a box that comes up in between is in the table only, and the press that closes it changes no picture. A `press #N` whose element is gone from a whole table read for a later frame now counts as a change (step check and the done check); an `unchanged` table, or a new one that still has the element, is still no change | this fork | upstream does the same |
| issue #97 | "Too many requests" asks for its time | On such a page a try goes out only once the waits there, as long as they took, add up to the longest time the page names (seconds, minutes, hours in English, Japanese and Korean; 5 s when it names none). After 3 tries the run stops and tells the person in fixed words (code `human_check`). "Checking your browser" stays wait-only | this fork | upstream recognizes such checks |
| issue #113 | Review of checks for a person and field errors | A check is also found with a curly apostrophe, full-width letters or a no-break space; "1分30秒" or "1 minute 30 seconds" is one time (90 s), and "1h" is read; once the screen has no check, a later question is no `human_check`. A field label counts as named only as a whole word ("Age" is not in "message"), and a mark in brackets before it (【必須】氏名) is left out | this fork | upstream recognizes such checks |
| issue #117 | Test lab: smoke without a model | Without a model, `--preset smoke` skips the runs the script cannot play (requirements on, or several steps), marks them "needs model", counts them apart and does not fail; with a model they run. `scripts/lab/`, `docs/test-lab.md`. No product code | this fork | |
| issue #120 | Every money button asks the person | Fund, swap, trade, bid, bet, wager, a Cancel with a plan, membership, renewal or trial, and their Korean, Japanese and Chinese words stay on the classification floor, so the supervisor never clears them; plain Cancel and Follow still go to the supervisor | this fork | upstream has no supervised mode |

## Settings this branch adds

Config file `~/.config/freefall/config.toml` (or `FREEFALL_<NAME>` variables):

```toml
# The model on another computer of your network (patch 5)
[base_urls]
ollama = "http://192.168.0.20:11434/v1"

local_networks = ["127.0.0.0/8", "::1/128", "10.0.0.0/8", "172.16.0.0/12",
                  "192.168.0.0/16", "169.254.0.0/16", "fc00::/7", "fe80::/10"]  # the default

privacy_route = "ollama:qwen3-vl:8b"   # patch 6: local planner for private steps ("" = off)
privacy_route_decider = "local"        # its safety checker (must be local)
privacy_check_model = ""               # optional local model check, slow, off

redact_screen = "on"                   # patch 1-2 (forced on while privacy_route is set)
mask_personal_fields = true            # patch 4 (default on)
local_only = false                     # patch 3: true refuses every hosted model
allowed_hosts = ["www.example.*.ac.jp"]  # patch 7 ([] = any site)
local_only_keys = [{ keys = "cmd+shift+y", hint = "fills the personal fields of the web form on screen" }]  # patch 18
known_values = { salt = "<32+ hex>", hashes = ["<64 hex>", ...], lengths = [2, 4, 11] }  # patch 19 (or a list of these)
receipts = true                        # patch 11, in <data_dir>/receipts
evidence_retention_days = 7
log_redacted = true                    # patch 12
```

A `freefall.toml` in the working folder may set only the keys on upstream's
allow list (`CWD_CONFIG_ALLOWED`, since 97f98bf); every other key is ignored
with a warning. Of the fork's settings it may turn `local_only`,
`mask_personal_fields`, `log_redacted`, `redact_screen` and `receipts` on,
never off, and may not set `privacy_route`, `local_networks`, `allowed_hosts`,
`local_only_keys` or `known_values`. `known_values` is not read from an
environment variable.

Flags (`freefall serve` and `freefall run`): `--local-only`,
`--privacy-route SPEC`, `--allowed-host PATTERN` (repeatable).

MCP `freefall_run_task`: `local_only: true`, `privacy_route: "<local spec>"`,
`allowed_hosts: ["<pattern>", ...]` (narrows the configured list),
`receipts_dir: "<absolute folder>"` (patch 14),
`local_only_keys: [{"keys": "cmd+shift+y", "hint": "..."}]` (patch 18, added
to the configured list),
`known_values: [{"salt": "...", "hashes": [...], "lengths": [...]}]` (patch 19,
added to the configured entries).
`freefall_task_status` adds `final_state`, `reason` and `receipt`.

macOS app: `defaults write <bundle id> MaskPersonalFields -bool NO` (or
`FREEFALL_MASK_PERSONAL_FIELDS=0`) turns field masking off in the client;
Settings > Privacy > Never touch lists apps it must never act in.

## local_read: how a local program gets the text

The step is started over MCP (`freefall_run_task`, `read_only` and
`local_read` true) or with `supervised_run` on the control socket. The reply
has `task_id` and `local_chunks`. Then, on the brain's control socket (one
JSON line each way; on Windows add the endpoint file's `token`):

```
{"op": "local_read", "id": <task_id>}
{"value": {"task_id": ..., "chunk": 1, "chunks": 3, "text": "line\nline",
           "next": "<token>", "complete": true, "frame": [1280, 800]}}
{"op": "local_read", "id": <task_id>, "token": "<token>"}
```

`next` is null on the last chunk. A chunk has at most 4000 characters, a read
200000; `complete` false: something was not read, or a page was withheld
because its site is not in `allowed_hosts` or not known. When nothing else is
left the step is refused (`site_not_allowed`), and so is a macOS app too old to
name the sites (`client_cannot_read`). Refused: `{"value":
{"state": "refused", "code": "unknown_read" | "bad_token"}}`.

## known_values: how a caller makes an entry

Freefall never gets the values, only salted hashes, so a client in any
language must build them exactly so (`src/freefall/known_values.py`,
`make_entry` is the reference):

1. `normalize(value)`: Unicode NFKC; case fold (Python `str.casefold`);
   hiragana U+3041..U+3096 to katakana (+0x60); drop every whitespace
   character and every one of `-‐‑‒–—―−ー・·` (after NFKC, so full-width
   `－`, `･` and the ideographic space go too). Keep only values of 2 to 64
   code points after this.
2. `hash = hex(HMAC-SHA256(key = salt, msg = UTF-8(normalize(value))))`,
   lower case. The salt is random, 16 bytes or more, sent as lowercase hex.
3. Entry: `{"salt": hex, "hashes": [hash, ...], "lengths": [len(normalize(value)), ...]}`
   (at most 2048 hashes, 16 distinct lengths, 8 entries).

Example: `山田　太郎`, `やまだ たろう`, `ﾔﾏﾀﾞ ﾀﾛｳ` normalize to `山田太郎` and
`ヤマダタロウ`; `090-1234-5678` to `09012345678`; `Ann Lee` to `annlee`. Hash
each part that may appear alone too (surname, given name, the street part of
an address), and leave out parts that are common words: every listed part
is personal information wherever it appears. Screen text is normalized the
same way and every run of a listed length is hashed (about a microsecond
a run: 1000 characters with 6 lengths take about 6 ms); a run whose end
is an ASCII letter or digit must not continue into another (Ann is not in
Annual). Matches are labelled `[KNOWN_n]` and never typed back. Keep the
values and the salt in the caller (an OS keychain, say): the entry is all
freefall sees, keeps in config or logs.

## check fields: whether a filled form holds the user's own values

Register the answers in a terminal, once. Each value is asked for without
showing it, never taken as an argument or from a pipe:

```sh
/Applications/Freefall.app/Contents/MacOS/Freefall answers   # --clear removes them
```

- The app keeps `~/.config/freefall/field-answers.json` (0600; a file others
  can read is not used): per kind a random salt, a PBKDF2 hash (200 000
  rounds) and a count of wrong values. A phone number, a postal code or a
  date can still be found from its hash by someone who has the file and tries
  them all; the slow hash only makes that costly. The same goes for a backup
  of the file, and putting an old copy back also restores its count.
- Who sees what. The app: the field's value, the hash and the comparison, in
  its own process. The brain, any model, the run log: kind and result. The
  supervisor: the same fixed words, as `fields` in `freefall_task_status`,
  gone once the executor acts again. A page outside `allowed_hosts` and a
  never-touch app are not read.
  Values, hashes and field names go to none of them. No MCP argument, config
  key or message to the app can set or change an answer.
- Not a way to guess. A field Freefall typed or pasted into with keys is
  `unverified`. A kind takes 5 different wrong values in all, counted in the
  file before the result is told; after that it is `unverified`, for the right
  value too, until the user registers it again. A field in several boxes gives
  one result, never one per box.
- The same value: full and half width, composed forms, case, spaces, hyphens
  (kept between the numbers of an address), hiragana and katakana, +81 and
  +82 before a mobile number, 1丁目2番3号, and dates with a four-digit year.
  A name in two boxes must be divided as it was registered.
- `unverified` whenever it is not certain: part of a number, 03/04/1990, an
  invisible character, boxes divided or ordered unusually, a middle name, a
  field that could not be read or that nobody sees (no size, beside the
  window), all fields after a text such as 緊急連絡先 or 勤務先 until the next
  heading, two fields of a kind that differ, a window not read in full, no
  answer registered.

It differs from `known_values`: those come from a caller, go to the brain and
only hide text; these come from the user, stay in the app and only compare.

Limits:

- `match` says that a field labelled so holds the user's value when it was
  read, not that this value belongs there. Labels and headings come from the
  page and are matched with word lists in Japanese, Korean and English: under
  a heading the lists do not know (someone else's part of the form), the
  user's own value still reads `match`. So does a phone number beside a
  country chosen by name without its code.
- A page can still hide a field in a way the check cannot see (transparent,
  covered, scrolled far away).
- Radio buttons, era years and landlines with +81 or +82 are not compared;
  an address worded differently (St., Street) is a `mismatch`.
- A wrong value put in by the mouse (a menu's Paste, a pop-up), by a link, or
  into a field its page built again counts toward the 5. Five tries are few for
  a phone number, but enough to find a birth day whose year and month are
  known about one time in six.
- The reader is tested with made-up pages, not yet with a form in a real
  browser. The macOS app only.

## Limits

- Names are found only as fields, by their labels (氏名, 성명, Name ...),
  or as known_values; another person's name in free text is not. Addresses
  without a label are found in Japanese and Korean street forms only (a
  company's address on a page counts too); other countries' addresses,
  ones with no house number, and ones split over several elements are not.
  No name or address model is used. Numbers that could be dates, prices or
  order numbers (13 digits in one run, 0312345678, 94105, 1234567) count
  only next to a cue such as 주민, 電話, ZIP or 口座; a dashed Korean
  registration number (YYMMDD-NNNNNNN) or SSN (NNN-NN-NNNN) always counts.
- Gate 1 reads the accessibility text: a screen with no element table goes
  to the local route (fail closed); text drawn only as pixels is not seen.
  Live mode is not routed: a screen gate 1 flags is withheld from the Live
  model instead (patch 20). Without `local_only` or `privacy_route`, a Live
  frame with no element table (no target app) cannot be checked and is sent,
  with only the client's own field masks; the user's voice always goes to
  the Live model as spoken.
- Gate 2 masks by element bounds from the table; the macOS client also
  masks personal fields in the frame itself. Other clients rely on the brain.
- A name in `local_networks` is resolved when checked and again when used.
- local_only_keys knows only the keys the brain sends: a key the planner
  reaches some other way (a click on an extension's button) is not covered.
  A hosted turn reads `hold` lines of earlier turns as they were.
- The Windows and Linux clients read typed text back with a target app only.
  A field they cannot read, or one of 200 characters or more without the
  text in the part they read, is recorded as unchecked.
