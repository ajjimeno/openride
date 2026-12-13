---
type: added
---
- Accounts service: owners can set the mail server (host, port, encryption, login, password, sender) at /admin/mail without a restart, and send themselves a test email. Saved settings win over the environment's, field by field, and the page shows where each value comes from. The password is stored encrypted and never shown again.
- Accounts service: /admin warns when mail still goes to the local test inbox, so confirmation emails aren't really going out.
- Accounts service: /admin lists every account, 50 a page, with filters (email not confirmed, disabled, administrators, two-step login on or off) and sorting by creation or last login.
- Accounts service: administrators can invite someone by email (they choose their password from the link), send a new confirmation link, mark an address confirmed, move an account to a new address (it moves once the new inbox confirms), and delete an account after typing its email address.
- Accounts service: administrators can make other accounts administrators from the admin pages, and take the role back. The owners named in OPENRIDE_ACCOUNTS_ADMINS keep their role whatever the pages say, only an owner can change an owner's account, and every administrator still needs two-step login.
