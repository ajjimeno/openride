"""The pages of the accounts service. Plain HTML: every value that came from a rider goes
through ``esc``. The one script (static/accounts.js) adds the "Show password" box; every
page works without it."""
from __future__ import annotations

from html import escape as esc

from .passwords import MAX_LENGTH, MIN_LENGTH


def layout(title: str, body: str) -> str:
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>{esc(title)} · openride</title><link rel="stylesheet" href="/static/accounts.css">
<script src="/static/accounts.js" defer></script></head>
<body><main><p class="brand">open<span>ride</span></p>
{body}
</main></body></html>"""


def _field(name: str, label: str, kind: str, value: str, errors: dict, hint: str = "", attrs: str = "") -> str:
    err = errors.get(name, "")
    described = " ".join(x for x in (f"{name}-hint" if hint else "", f"{name}-error" if err else "") if x)
    extra = (" aria-invalid=true" if err else "") + (f' aria-describedby="{described}"' if described else "")
    html = (f'<label for="{name}">{esc(label)}</label>'
            f'<input id="{name}" name="{name}" type="{kind}" value="{esc(value)}" required {attrs}{extra}>')
    if hint:
        html += f'<p class="hint" id="{name}-hint">{esc(hint)}</p>'
    if err:
        html += f'<p class="error" id="{name}-error">{esc(err)}</p>'
    return html


def signup(csrf: str, values: dict | None = None, errors: dict | None = None) -> str:
    v, e = values or {}, errors or {}
    return layout("Create your account", f"""<h1>Create your account</h1>
<p class="dim">Your rider profile, your rides and your results, wherever you ride.</p>
{f'<p class="notice" role="alert">{esc(e["form"])}</p>' if e.get("form") else ''}
<form method="post" action="/signup" novalidate>
<input type="hidden" name="csrf" value="{esc(csrf)}">
<div class="trap" aria-hidden="true"><label for="website">Leave this empty</label>
<input id="website" name="website" type="text" tabindex="-1" autocomplete="off"></div>
{_field("name", "Name", "text", v.get("name", ""), e, "Shown to other riders.", 'autocomplete="nickname" maxlength="40"')}
{_field("email", "Email", "email", v.get("email", ""), e, "", 'autocomplete="email" maxlength="254" spellcheck="false"')}
{_field("password", "Password", "password", "", e,
        f"At least {MIN_LENGTH} characters. A few unrelated words work well; a password manager works best.",
        f'autocomplete="new-password" minlength="{MIN_LENGTH}" maxlength="{MAX_LENGTH}"')}
{_field("password2", "Repeat password", "password", "", e, "",
        f'autocomplete="new-password" minlength="{MIN_LENGTH}" maxlength="{MAX_LENGTH}"')}
<label class="check" for="terms"><input id="terms" name="terms" type="checkbox" value="yes" required
{' aria-invalid=true' if e.get("terms") else ''}>
<span>I agree to the <a href="/terms">terms</a> and the <a href="/privacy">privacy policy</a>.</span></label>
{f'<p class="error">{esc(e["terms"])}</p>' if e.get("terms") else ''}
<button>Create account</button>
</form>
<p class="foot">Already have an account? <a href="/login">Log in</a></p>""")


def sent() -> str:
    return layout("Check your inbox", """<h1>Check your inbox</h1>
<p>If that address can be used for a new account, we have sent it a link to confirm it.
The link works for one hour.</p>
<p class="dim">Nothing there? Look in the spam folder, or <a href="/signup">sign up again</a> to get a new link.</p>""")


def confirm(csrf: str, token: str) -> str:
    return layout("Confirm your email", f"""<h1>Confirm your email</h1>
<p>Press the button to finish creating your openride account.</p>
<form method="post" action="/verify">
<input type="hidden" name="csrf" value="{esc(csrf)}"><input type="hidden" name="token" value="{esc(token)}">
<button>Confirm my email</button></form>""")


def verified(name: str) -> str:
    return layout("Email confirmed", f"""<h1>Email confirmed</h1>
<p>Welcome, {esc(name)}. Your account is ready.</p>
<p><a href="/login">Log in</a></p>""")


def bad_link(kind: str = "confirm") -> str:
    if kind == "reset":
        text = 'Reset links work once, for 30 minutes. <a href="/forgot">Ask for a new one</a>.'
    else:
        text = ('Confirmation links work once, for one hour. <a href="/signup">Sign up again</a> with the same '
                'email address to get a new one.')
    return layout("This link no longer works", f"<h1>This link no longer works</h1>\n<p>{text}</p>")


def _new_password_fields(errors: dict) -> str:
    attrs = f'autocomplete="new-password" minlength="{MIN_LENGTH}" maxlength="{MAX_LENGTH}"'
    return (_field("password", "New password", "password", "", errors,
                   f"At least {MIN_LENGTH} characters. A few unrelated words work well; a password manager works best.", attrs)
            + _field("password2", "Repeat new password", "password", "", errors, "", attrs))


def _notice(errors: dict) -> str:
    return f'<p class="notice" role="alert">{esc(errors["form"])}</p>' if errors.get("form") else ""


def login(csrf: str, email: str = "", errors: dict | None = None) -> str:
    e = errors or {}
    return layout("Log in", f"""<h1>Log in</h1>
{_notice(e)}
<form method="post" action="/login" novalidate>
<input type="hidden" name="csrf" value="{esc(csrf)}">
{_field("email", "Email", "email", email, e, "", 'autocomplete="username" maxlength="254" spellcheck="false"')}
{_field("password", "Password", "password", "", e, "", f'autocomplete="current-password" maxlength="{MAX_LENGTH}"')}
<button>Log in</button>
</form>
<p class="foot"><a href="/forgot">Forgot your password?</a> · <a href="/signup">Create an account</a></p>""")


def account(csrf: str, user, note: str = "") -> str:
    return layout("Your account", f"""<h1>{esc(user["display_name"])}</h1>
<p class="dim">{esc(user["email"])}</p>
{f'<p class="ok" role="status">{esc(note)}</p>' if note else ''}
<p><a href="/account/password">Change password</a></p>
<form method="post" action="/logout"><input type="hidden" name="csrf" value="{esc(csrf)}">
<button class="quiet">Log out</button></form>
<form method="post" action="/logout/everywhere"><input type="hidden" name="csrf" value="{esc(csrf)}">
<button class="quiet">Log out on every device</button></form>""")


def change_password(csrf: str, errors: dict | None = None) -> str:
    e = errors or {}
    return layout("Change password", f"""<h1>Change password</h1>
{_notice(e)}
<form method="post" action="/account/password" novalidate>
<input type="hidden" name="csrf" value="{esc(csrf)}">
{_field("current", "Current password", "password", "", e, "", f'autocomplete="current-password" maxlength="{MAX_LENGTH}"')}
{_new_password_fields(e)}
<button>Change password</button>
</form>
<p class="foot"><a href="/account">Back to your account</a></p>""")


def forgot(csrf: str, email: str = "", errors: dict | None = None) -> str:
    e = errors or {}
    return layout("Reset your password", f"""<h1>Reset your password</h1>
<p class="dim">Enter your account's email address and we will send it a link to choose a new password.</p>
{_notice(e)}
<form method="post" action="/forgot" novalidate>
<input type="hidden" name="csrf" value="{esc(csrf)}">
{_field("email", "Email", "email", email, e, "", 'autocomplete="username" maxlength="254" spellcheck="false"')}
<button>Send the link</button>
</form>
<p class="foot"><a href="/login">Back to log in</a></p>""")


def forgot_sent() -> str:
    return layout("Check your inbox", """<h1>Check your inbox</h1>
<p>If that address has an openride account, we have sent it a link to choose a new password.
The link works for 30 minutes.</p>
<p class="dim">Nothing there? Look in the spam folder, or <a href="/forgot">ask again</a>.</p>""")


def reset(csrf: str, token: str, errors: dict | None = None) -> str:
    e = errors or {}
    return layout("Choose a new password", f"""<h1>Choose a new password</h1>
{_notice(e)}
<form method="post" action="/reset" novalidate>
<input type="hidden" name="csrf" value="{esc(csrf)}"><input type="hidden" name="token" value="{esc(token)}">
{_new_password_fields(e)}
<button>Set new password</button>
</form>""")


def reset_done() -> str:
    return layout("Password changed", """<h1>Password changed</h1>
<p>Your password has been changed and every device has been logged out.</p>
<p><a href="/login">Log in</a></p>""")


def message(title: str, text: str) -> str:
    return layout(title, f"<h1>{esc(title)}</h1><p>{esc(text)}</p>")


def legal(title: str) -> str:
    return layout(title, f"""<h1>{esc(title)}</h1>
<p class="notice">Draft. Whoever runs this openride accounts service has to write this page
before opening sign-up to the public.</p><p><a href="/signup">Back to sign-up</a></p>""")


# ----------------------------------------------------------------- emails --
def verify_email(name: str, link: str) -> tuple[str, str]:
    return "Confirm your openride account", f"""Hi {name},

Confirm your email address to finish creating your openride account:

{link}

The link works once, for one hour.

If you didn't sign up for openride, ignore this email: without the link, no account is created.
"""


def already_registered(base: str) -> tuple[str, str]:
    return "You already have an openride account", f"""Hi,

Someone, probably you, tried to create an openride account with this email address,
but it already has one. Nothing has been changed.

Log in:                {base}/login
Forgot your password:  {base}/forgot

If this wasn't you, there is nothing you need to do.
"""


def password_reset(name: str, link: str) -> tuple[str, str]:
    return "Choose a new openride password", f"""Hi {name},

Use this link to choose a new password for your openride account:

{link}

The link works once, for 30 minutes.

If you didn't ask for this, ignore this email: your password stays as it is.
"""


def password_changed(name: str, base: str) -> tuple[str, str]:
    return "Your openride password was changed", f"""Hi {name},

The password of your openride account was just changed, and every other device
was logged out.

If this was you, there is nothing to do. If it wasn't, take the account back by
choosing a new password now:

{base}/forgot
"""
