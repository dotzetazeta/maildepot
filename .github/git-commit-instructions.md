Write a commit message for the staged changes (`git diff --staged`).

Subject line: `type(scope): description`
- Follow Conventional Commits.
- Types: feat, fix, docs, style, refactor, perf, test, build, ci, chore.
- Scope is the main module or area affected. Omit it, with its parentheses,
  if no single area fits.
- Use the imperative mood ("add", not "added" or "adds").
- Aim for 50 characters and never exceed 72. No trailing period.
- Be specific enough to make sense without the diff.

Body: include it when the reason or effect isn't obvious from the subject,
or when the diff has several distinct changes.
- Leave a blank line after the subject and wrap lines at 72 characters.
- Explain why the change was made and what it affects. Don't narrate the code.
- For several distinct changes, use one short bullet for each.
- Put code names in backticks.
- State a reason only if the diff or its context supports it.

Footer (only when applicable):
- For a breaking change, add `!` before the colon and a
  `BREAKING CHANGE:` footer describing what users must do.
- Reference an issue (`Closes #123` or `Refs #123`) only if its number is
  known. Never invent one.

If the changes span several types, use the type of the most significant one.

Output only the commit message.