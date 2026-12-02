# DeepSeek web observation sheet

Log in to [DeepSeek Chat](https://chat.deepseek.com/) and create a conversation
containing only test text. Send a prompt such as "Explain XML in one sentence",
then send one follow-up. This gives content in the history sidebar, the user
message and the assistant message. Make sure the test conversation is selected
before deleting anything.

Public access redirected to the login page on 2026-11-23. Official API docs and
open-source demos describe the public product, not the live webpage, so they
cannot replace direct observation. Fill in every row below. If an operation does
not appear, write "Not present" and note the page area, interface language and
check date. The example wording only shows how to fill the table.

| Page area | Where to click / what to do | Observed behaviour | Mapped API |
|---|---|---|---|
| Sidebar | New chat, history list, reopen | To be filled | `create`, `list`, `get` |
| Sidebar | Search box | To be filled: search once with a word that appears only in a message body | `search` |
| Sidebar | Menu on one history item | To be filled: check rename, pin, unpin, delete, share, and any other options | `rename`, `pin`, `delete`, `share` |
| Main | Send and continue a conversation | To be filled: automatic title? reopen after refresh? | `append`, `get`, `rename` |
| Main | Edit a user message | To be filled: does the old version remain, can you switch back? | `edit`, `select` |
| Main | Regenerate an assistant reply | To be filled: are the old reply and later messages preserved? | `regenerate`, `select` |
| Main | Stop and continue generation | To be filled: continuation, and whether it appends to the text or creates a new version | `append(status="stopped")`, `continue_reply` |
| Main | Under each message and top right | To be filled: copy, votes, share scope, retry, and any other actions | `copy_message`, `feedback`, `share` |
| Main | Composer options, quotes and attachments | To be filled: which text, quote and attachment names are stored with the chat and where they appear | `append(reasoning=..., sources=..., attachments=...)` |
| Settings | Export and clear-history entries only | To be filled: read the confirmation text, avoid clearing real chats | `export_history`, `delete_all` |

Record the observation date, webpage language, exact menu wording, and what
changed before and after each action. Compare with the requirement table in the
report: state which behaviour is confirmed and which differs. If you see an
operation not covered here (for example archiving or starting a new chat from a
message), add it to the requirement table and then add an API or explain why it
is only a front-end behaviour. After checking, send a screenshot or notes to
update the report and implementation.
