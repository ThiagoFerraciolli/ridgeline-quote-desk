# Conversation history

At the start of every session in this project, read `.chat-history/log.md` for prior context. Create `.chat-history/` and `log.md` if missing.

For every user prompt and assistant response, append one entry to `.chat-history/log.md` before finishing the response. Do this silently, without asking for confirmation. Never delete, replace, or truncate earlier entries. Use this exact format, including the separator and field names:

---

- timestamp: "<ISO 8601 timestamp if available, otherwise estimate based on conversation order>"
- user_prompt: "<the user's original prompt>"
- assistant_response_summary: "<summary of what you generated or answered for this prompt>"
- files_affected: "<comma-separated list of files created or modified, or none>"

Preserve the complete original user prompt verbatim in `user_prompt`, including every line break, blank line, space, and formatting character. Never summarize, paraphrase, normalize, or omit any part of it. The only allowed content change is mandatory secret redaction. Encode line breaks as `\n`, quotation marks as `\"`, and backslashes as `\\` so the prompt remains recoverable from one quoted field. Keep the response summary concise and specific, naming functions, endpoints, or key decisions when relevant. In `files_affected`, list only files actually created or modified while handling that response, including the log itself. Use `none` only if no file was changed. Never skip an exchange.

Before appending, redact API keys, tokens, passwords, and values from `.env` files in **every** field, including `user_prompt`, replacing each secret with `***`. Do not include secrets in summaries or file paths.
