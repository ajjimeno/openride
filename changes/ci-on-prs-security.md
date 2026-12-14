---
type: security
---
- Accounts service: the mail server settings (server, login and From address) refuse line breaks and other control characters on every Python version, and the From address must be exactly one address, so an administrator's form can't add mail headers or SMTP commands. Mail with a line break in its recipient or subject is never sent.
