"""The pages of the accounts service. Plain HTML: every value that came from a rider goes
through ``esc``. The one script (static/accounts.js) adds the "Show password" box; every
page works without it."""
from __future__ import annotations

import time
from html import escape as esc

from . import profile
from .passwords import MAX_LENGTH, MIN_LENGTH


def layout(title: str, body: str, wide: bool = False) -> str:
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>{esc(title)} · openride</title><link rel="stylesheet" href="/static/accounts.css">
<script src="/static/accounts.js" defer></script></head>
<body><main{' class="wide"' if wide else ''}><p class="brand">open<span>ride</span></p>
{body}
</main></body></html>"""


def _field(name: str, label: str, kind: str, value: str, errors: dict, hint: str = "", attrs: str = "", required: bool = True) -> str:
    err = errors.get(name, "")
    described = " ".join(x for x in (f"{name}-hint" if hint else "", f"{name}-error" if err else "") if x)
    extra = (" aria-invalid=true" if err else "") + (f' aria-describedby="{described}"' if described else "")
    html = (f'<label for="{name}">{esc(label)}</label>'
            f'<input id="{name}" name="{name}" type="{kind}" value="{esc(value)}" {"required" if required else ""} {attrs}{extra}>')
    if hint:
        html += f'<p class="hint" id="{name}-hint">{esc(hint)}</p>'
    if err:
        html += f'<p class="error" id="{name}-error">{esc(err)}</p>'
    return html


def _providers(providers, verb: str) -> str:
    """Links to sign in through Google or Microsoft, when the service has them set up."""
    if not providers:
        return ""
    links = "".join(f'<a class="provider" href="/login/{esc(p.key)}">{verb} with {esc(p.name)}</a>' for p in providers)
    return (f'<div class="providers"><p class="or">or</p>{links}'
            '<p class="hint">Continuing with one of these creates your openride account if you don\'t have one, '
            'and means you agree to the <a href="/terms">terms</a> and the <a href="/privacy">privacy policy</a>.</p></div>')


def _hint(hint: str) -> str:
    """A note that this page was opened at another address than the service's own."""
    return f'<p class="notice" role="note">{esc(hint)}</p>' if hint else ""


def signup(csrf: str, values: dict | None = None, errors: dict | None = None, providers=(), hint: str = "") -> str:
    v, e = values or {}, errors or {}
    return layout("Create your account", f"""<h1>Create your account</h1>
<p class="dim">Your rider profile, your rides and your results, wherever you ride.</p>
{_hint(hint)}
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
{_providers(providers, "Sign up")}
<p class="foot">Already have an account? <a href="/login">Log in</a></p>""")


def sent(origin: str = "", hint: str = "") -> str:
    where = f" It opens at {esc(origin)}." if origin else ""
    return layout("Check your inbox", f"""<h1>Check your inbox</h1>
<p>If that address can be used for a new account, we have sent it a link to confirm it.
Open the link within one hour in this browser, the one where you signed up.{where}</p>
{_hint(hint)}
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


def bad_link(kind: str = "confirm", origin: str = "", hint: str = "") -> str:
    """``origin``: the service's public address (its emailed links open there)."""
    if kind == "reset":
        text = 'Reset links work once, for 30 minutes. <a href="/forgot">Ask for a new one</a>.'
        return layout("This link no longer works", f"<h1>This link no longer works</h1>\n<p>{text}</p>{_hint(hint)}")
    at = f" at <strong>{esc(origin)}</strong>" if origin else ""
    signup_url = f"{esc(origin)}/signup" if origin else "/signup"
    text = (f"Confirmation links work once, for one hour, and only in the same browser where you signed up{at}. "
            "Opening it in another browser, a private window or another app's built-in browser doesn't work.")
    loop = ""
    if any(h in origin for h in ("://127.0.0.1", "://localhost", "://[::1]")):
        loop = ("<p>On this computer, <strong>localhost</strong> and <strong>127.0.0.1</strong> are different "
                f"addresses to a browser: if you signed up at the other one, sign up again at {esc(origin)}.</p>")
    return layout("This link no longer works", f"""<h1>This link no longer works</h1>
<p>{text}</p>{loop}{_hint(hint)}
<p><a href="{signup_url}">Sign up again</a> with the same email address, in the browser you will open the email in, to get a new link.</p>""")


def _new_password_fields(errors: dict) -> str:
    attrs = f'autocomplete="new-password" minlength="{MIN_LENGTH}" maxlength="{MAX_LENGTH}"'
    return (_field("password", "New password", "password", "", errors,
                   f"At least {MIN_LENGTH} characters. A few unrelated words work well; a password manager works best.", attrs)
            + _field("password2", "Repeat new password", "password", "", errors, "", attrs))


def _notice(errors: dict) -> str:
    return f'<p class="notice" role="alert">{esc(errors["form"])}</p>' if errors.get("form") else ""


def login(csrf: str, email: str = "", errors: dict | None = None, providers=()) -> str:
    e = errors or {}
    return layout("Log in", f"""<h1>Log in</h1>
{_notice(e)}
<form method="post" action="/login" novalidate>
<input type="hidden" name="csrf" value="{esc(csrf)}">
{_field("email", "Email", "email", email, e, "", 'autocomplete="username" maxlength="254" spellcheck="false"')}
{_field("password", "Password", "password", "", e, "", f'autocomplete="current-password" maxlength="{MAX_LENGTH}"')}
<button>Log in</button>
</form>
{_providers(providers, "Log in")}
<p class="foot"><a href="/forgot">Forgot your password?</a> · <a href="/signup">Create an account</a></p>""")


def login_code(csrf: str, errors: dict | None = None) -> str:
    e = errors or {}
    return layout("Enter your code", f"""<h1>Enter your code</h1>
<p class="dim">Open your authenticator app and type the six digits it shows for openride.</p>
{_notice(e)}
<form method="post" action="/login/code" novalidate>
<input type="hidden" name="csrf" value="{esc(csrf)}">
{_field("code", "Code", "text", "", e, "Lost your phone? Type one of your recovery codes instead.",
        'autocomplete="one-time-code" inputmode="text" maxlength="20" spellcheck="false" autofocus')}
<button>Log in</button>
</form>
<p class="foot"><a href="/login">Start again</a></p>""")


def account(csrf: str, user, note: str = "") -> str:
    return layout("Your account", f"""<h1>{esc(user["display_name"])}</h1>
<p class="dim">{esc(user["email"])}</p>
{f'<p class="ok" role="status">{esc(note)}</p>' if note else ''}
{rider_stats(user)}
<p><a href="/account/profile">Edit rider profile</a></p>
<h2>Account settings</h2>
<p><a href="/account/email">Change email address</a></p>
<p><a href="/account/security">Security: password, two-step login, devices</a></p>
<p><a href="/account/export">Download account data</a></p>
<p><a class="danger" href="/account/delete">Delete account</a></p>
<form method="post" action="/logout"><input type="hidden" name="csrf" value="{esc(csrf)}">
<button class="quiet">Log out</button></form>
<form method="post" action="/logout/everywhere"><input type="hidden" name="csrf" value="{esc(csrf)}">
<button class="quiet">Log out on every device</button></form>""")


def change_password(csrf: str, errors: dict | None = None, forced: bool = False) -> str:
    e = errors or {}
    why = ('<p class="notice" role="alert">Your password has appeared in a data breach somewhere else, so anyone could '
           'try it here. Choose a new one to carry on.</p>') if forced else ""
    return layout("Change password", f"""<h1>Change password</h1>
{why}{_notice(e)}
<form method="post" action="/account/password" novalidate>
<input type="hidden" name="csrf" value="{esc(csrf)}">
{_field("current", "Current password", "password", "", e, "", f'autocomplete="current-password" maxlength="{MAX_LENGTH}"')}
{_new_password_fields(e)}
<button>Change password</button>
</form>
<p class="foot"><a href="/account/security">Back to security</a></p>""")


def no_password(providers: str) -> str:
    return layout("Password", f"""<h1>You have no password</h1>
<p>You log in with {esc(providers)}. To add a password as well, <a href="/forgot">ask for a reset link</a>
for your account's email address and choose one.</p>
<p class="foot"><a href="/account/security">Back to security</a></p>""")


# ---------------------------------------------------------------- security --
EVENTS = {
    "signup": "Account created", "email_confirmed": "Email address confirmed", "login": "Logged in",
    "login_failed": "Wrong password", "new_device": "First login from this browser", "logout": "Logged out",
    "logout_all": "Logged out on every device", "session_ended": "A device was logged out",
    "password_changed": "Password changed", "reset_requested": "Password reset link requested",
    "password_reset": "Password reset by email", "breached_password": "Password found in a data breach",
    "2fa_on": "Two-step login turned on", "2fa_off": "Two-step login turned off", "2fa_failed": "Wrong login code",
    "recovery_used": "Logged in with a recovery code", "recovery_new": "New recovery codes made",
    "provider_linked": "Sign-in connected", "provider_unlinked": "Sign-in disconnected",
    "reauth": "Confirmed it was you", "app_connected": "App connected", "app_revoked": "App disconnected",
    "email_changed": "Email address changed", "export": "Account data downloaded",
    "server_signin": "Signed in to a race server's admin pages",
    "admin_disabled": "An administrator disabled the account", "admin_enabled": "An administrator enabled the account again",
    "admin_logout_all": "An administrator logged the account out on every device",
    "admin_app_revoked": "An administrator disconnected apps", "admin_2fa_reset": "An administrator turned two-step login off",
    "admin_action": "You made an administrator change",
}


def when(ts) -> str:
    return time.strftime("%d %b %Y, %H:%M UTC", time.gmtime(ts))


def browser(user_agent: str) -> str:
    """A browser's own description of itself, shortened to something a person recognises."""
    ua = user_agent or ""
    name = next((label for mark, label in (("Edg/", "Edge"), ("OPR/", "Opera"), ("Firefox/", "Firefox"), ("Chrome/", "Chrome"),
                                           ("Safari/", "Safari"), ("curl/", "curl")) if mark in ua), "")
    system = next((label for mark, label in (("iPhone", "iPhone"), ("iPad", "iPad"), ("Android", "Android"), ("Windows", "Windows"),
                                             ("Mac OS X", "macOS"), ("Linux", "Linux")) if mark in ua), "")
    return " on ".join(x for x in (name, system) if x) or "Unknown browser"


def _post(action: str, csrf: str, label: str, fields: str = "", quiet: bool = True) -> str:
    return (f'<form method="post" action="{action}"><input type="hidden" name="csrf" value="{esc(csrf)}">{fields}'
            f'<button{" class=quiet" if quiet else ""}>{esc(label)}</button></form>')


def _password_field(user, errors: dict) -> str:
    """Asked again before anything that changes how the account is protected."""
    if not user["password_hash"]:
        return ""
    return _field("current", "Your password", "password", "", errors, "", f'autocomplete="current-password" maxlength="{MAX_LENGTH}"')


def security(csrf: str, user, sessions, current_session: int, events, identities, providers, codes_left: int,
             note: str = "", errors: dict | None = None, apps=()) -> str:
    e = errors or {}
    linked = {i["provider"]: i for i in identities}
    has_password = bool(user["password_hash"])
    if user["totp_enabled_at"]:
        code = _field("code", "A code from your app, or a recovery code", "text", "", e, "",
                      'autocomplete="one-time-code" maxlength="20" spellcheck="false"')
        two_step = f"""<p>On since {when(user["totp_enabled_at"])}. Recovery codes left: <b>{codes_left}</b>.</p>
<form method="post" action="/account/2fa/codes"><input type="hidden" name="csrf" value="{esc(csrf)}">
{code}<button class="quiet">Make new recovery codes</button></form>
<form method="post" action="/account/2fa/disable"><input type="hidden" name="csrf" value="{esc(csrf)}">
{_password_field(user, e)}{code.replace('id="code"', 'id="code-off"').replace('for="code"', 'for="code-off"')}
<button class="quiet">Turn two-step login off</button></form>"""
    else:
        two_step = f"""<p class="dim">Off. With it on, logging in also takes a six-digit code from an authenticator app on your phone,
so a stolen password is not enough.</p>
<form method="post" action="/account/2fa/start"><input type="hidden" name="csrf" value="{esc(csrf)}">
{_password_field(user, e)}<button class="quiet">Set up two-step login</button></form>"""
    connect = ""
    for p in providers:
        if p.key in linked:
            connect += (f'<p>{esc(p.name)}: connected ({esc(linked[p.key]["email"])})</p>'
                        + _post(f"/account/disconnect/{esc(p.key)}", csrf, f"Disconnect {p.name}", _password_field(user, {})))
        else:
            connect += _post(f"/account/connect/{esc(p.key)}", csrf, f"Connect {p.name}", _password_field(user, {}))
    for key, i in linked.items():                       # connected earlier, the provider no longer set up
        if key not in {p.key for p in providers}:
            connect += f'<p class="dim">{esc(key.title())}: connected ({esc(i["email"])})</p>'
    reauth = ""
    if not has_password:                                # nothing to type: a fresh sign-in at the provider instead
        reauth = ('<p class="dim">Before changing two-step login or connected accounts, confirm it is you:</p>'
                  + "".join(_post(f"/account/confirm/{esc(p.key)}", csrf, f"Confirm with {p.name}")
                            for p in providers if p.key in linked))
    devices = "".join(
        f'<li><b>{esc(browser(x["user_agent"]))}</b>{" (this device)" if x["id"] == current_session else ""}<br>'
        f'<span class="dim">Logged in {when(x["created_at"])}{" from " + esc(x["ip"]) if x["ip"] else ""}; '
        f'last seen {when(x["last_seen_at"])}</span>'
        + ("" if x["id"] == current_session else
           _post("/account/sessions/end", csrf, "Log this device out", f'<input type="hidden" name="id" value="{x["id"]}">'))
        + "</li>" for x in sessions)
    connected = "".join(
        f'<li><b>{esc(a["label"] or a["app"])}</b><br>'
        f'<span class="dim">Connected {when(a["created_at"])}; '
        f'{"last used " + when(a["last_used_at"]) if a["last_used_at"] else "not used yet"}; '
        f'until {when(a["expires_at"])}</span>'
        + _post("/account/apps/revoke", csrf, "Revoke", f'<input type="hidden" name="id" value="{int(a["id"])}">')
        + "</li>" for a in apps)
    log = "".join(
        f'<li>{esc(EVENTS.get(x["kind"], x["kind"]))}{" (" + esc(x["detail"]) + ")" if x["detail"] else ""}<br>'
        f'<span class="dim">{when(x["at"])} · {"by an administrator" if x["actor"] else esc(browser(x["user_agent"]))}'
        f'{" · " + esc(x["ip"]) if x["ip"] else ""}</span></li>'
        for x in events)
    return layout("Security", f"""<h1>Security</h1>
{f'<p class="ok" role="status">{esc(note)}</p>' if note else ''}{_notice(e)}
<h2>Password</h2>
<p>{'<a href="/account/password">Change password</a>' if has_password else 'None: you log in through a connected account. <a href="/account/password">Add one</a>'}</p>
{reauth}
<h2>Two-step login</h2>
{two_step}
{f"<h2>Connected accounts</h2>{connect}" if connect else ""}
<h2>Devices</h2>
<ul class="list">{devices}</ul>
{_post("/logout/everywhere", csrf, "Log out on every device")}
<h2>Apps</h2>
<p class="dim">openride on your computers, signed in to race as you. Logging out on every device does not
disconnect apps. Changing or resetting your password does.</p>
<ul class="list">{connected or '<li class="dim">None connected.</li>'}</ul>
<h2>Recent activity</h2>
<ul class="list">{log or '<li class="dim">Nothing yet.</li>'}</ul>
<p class="foot"><a href="/account">Back to your account</a></p>""")


def connect_app(csrf: str, user, redirect_uri: str, state: str, port) -> str:
    hidden = (f'<input type="hidden" name="csrf" value="{esc(csrf)}">'
              f'<input type="hidden" name="redirect_uri" value="{esc(redirect_uri)}">'
              f'<input type="hidden" name="state" value="{esc(state)}">')
    return layout("Connect openride", f"""<h1>Connect openride</h1>
<p>Allow openride on this computer (port {int(port)}) to use your account, <b>{esc(user["display_name"])}</b>?</p>
<p>It will see your display name and account id, not your email. It can enter races as you
until you revoke it on your <a href="/account/security">security page</a>, for 180 days at most.</p>
<p class="dim">Only approve this if you just pressed Sign in in openride yourself.</p>
<form method="post" action="/connect/openride">{hidden}<input type="hidden" name="decision" value="allow">
<button>Approve</button></form>
<form method="post" action="/connect/openride">{hidden}<input type="hidden" name="decision" value="deny">
<button class="quiet">Cancel</button></form>""")


def connect_server(csrf: str, user, redirect_uri: str, state: str, host: str) -> str:
    hidden = (f'<input type="hidden" name="csrf" value="{esc(csrf)}">'
              f'<input type="hidden" name="redirect_uri" value="{esc(redirect_uri)}">'
              f'<input type="hidden" name="state" value="{esc(state)}">')
    return layout("Sign in to a race server", f"""<h1>Sign in to {esc(host)}</h1>
<p>Sign in to the admin pages of the race server at <b>{esc(host)}</b> as <b>{esc(user["display_name"])}</b>?</p>
<p>It will see your display name and account id, not your email. No app is connected: this only signs you in there.</p>
<p class="dim">Only approve this if you just pressed Sign in on that race server yourself.</p>
<form method="post" action="/connect/openride">{hidden}<input type="hidden" name="decision" value="allow">
<button>Sign in</button></form>
<form method="post" action="/connect/openride">{hidden}<input type="hidden" name="decision" value="deny">
<button class="quiet">Cancel</button></form>""")


def log_in_again(csrf: str, next_path: str, why: str) -> str:
    """A change that needs a recent login (admin pages, race server sign-in): log in again."""
    return layout("Log in again", f"""<h1>Log in again</h1>
<p>{esc(why)}</p>
<form method="post" action="/login/again"><input type="hidden" name="csrf" value="{esc(csrf)}">
<input type="hidden" name="next" value="{esc(next_path)}"><button>Log in again</button></form>
<p class="foot"><a href="/account">Back to your account</a></p>""")


def totp_setup(csrf: str, secret_grouped: str, uri: str, proof: str, errors: dict | None = None) -> str:
    e = errors or {}
    return layout("Set up two-step login", f"""<h1>Set up two-step login</h1>
<p>1. In an authenticator app (Google Authenticator, Microsoft Authenticator, 1Password, Aegis…),
add an account and choose to enter a setup key by hand. On this device you can also
<a href="{esc(uri)}">open the app directly</a>.</p>
<p>Account: <b>openride</b><br>Key: <code class="key">{esc(secret_grouped)}</code><br>
<span class="dim">Time-based, 6 digits.</span></p>
<p>2. Type the six digits the app now shows. Finish within five minutes or restart setup.</p>
{_notice(e)}
<form method="post" action="/account/2fa/confirm" novalidate>
<input type="hidden" name="setup" value="{esc(proof)}">
<input type="hidden" name="csrf" value="{esc(csrf)}">
{_field("code", "Code", "text", "", e, "", 'autocomplete="one-time-code" inputmode="numeric" maxlength="7" autofocus')}
<button>Turn two-step login on</button>
</form>
<p class="foot"><a href="/account/security">Cancel</a></p>""")


def recovery_codes(codes: list, first: bool) -> str:
    return layout("Recovery codes", f"""<h1>{'Two-step login is on' if first else 'New recovery codes'}</h1>
<p>Keep these recovery codes somewhere safe, away from your phone: a password manager, or on paper.
Each one logs you in once if you can't use your authenticator app.
<b>They are shown only now.</b>{'' if first else ' Your earlier codes no longer work.'}</p>
<pre class="codes">{esc(chr(10).join(codes))}</pre>
<p><a href="/account/security">I have saved them</a></p>""")


def provider_go(name: str, url: str, again: bool = False) -> str:
    if again:
        return layout("Confirm it is you", f"""<h1>Confirm it is you</h1>
<p>{esc(name)} will ask you to sign in again. Then, for five minutes, you can make one change to how your
openride account is protected.</p>
<p><a class="provider" href="{esc(url)}">Continue to {esc(name)}</a></p>
<p class="foot"><a href="/account/security">Cancel</a></p>""")
    return layout(f"Connect {name}", f"""<h1>Connect {esc(name)}</h1>
<p>You will be asked to log in to {esc(name)}. Afterwards you can log in to openride with it.</p>
<p><a class="provider" href="{esc(url)}">Continue to {esc(name)}</a></p>
<p class="foot"><a href="/account/security">Cancel</a></p>""")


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

Open this one-hour link in the browser where you signed up. It works once.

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


def new_login(name: str, what: str, at: str, ip: str, base: str) -> tuple[str, str]:
    return "New login to your openride account", f"""Hi {name},

Your openride account was just logged in to from a browser it hasn't seen before:

  {what}
  {at}{chr(10) + "  from " + ip if ip else ""}

If this was you, there is nothing to do. If it wasn't, change your password now and
log out every device:

{base}/account/security
{base}/forgot
"""


def two_step_changed(name: str, on: bool, base: str) -> tuple[str, str]:
    state = "on" if on else "off"
    return f"Two-step login was turned {state}", f"""Hi {name},

Two-step login was just turned {state} for your openride account.

If this wasn't you, change your password and check your account's security page:

{base}/account/security
{base}/forgot
"""


def recovery_code_used(name: str, left: int, base: str) -> tuple[str, str]:
    return "A recovery code was used to log in", f"""Hi {name},

One of your recovery codes was just used to log in to your openride account.
You have {left} left. You can make a new set on your security page:

{base}/account/security

If this wasn't you, change your password now: {base}/forgot
"""


def provider_changed(name: str, provider: str, connected: bool, base: str) -> tuple[str, str]:
    did = "connected to" if connected else "disconnected from"
    return f"{provider} was {did} your openride account", f"""Hi {name},

{provider} sign-in was just {did} your openride account.

If this wasn't you, change your password and check your security page:

{base}/account/security
{base}/forgot
"""


def breached_password(name: str, base: str) -> tuple[str, str]:
    return "Change your openride password", f"""Hi {name},

The password of your openride account has appeared in a data breach somewhere else.
openride itself was not breached, but anyone who has that list can now try the
password here, so you will be asked to choose a new one the next time you visit:

{base}/account/password
"""


def rider_stats(user):
    avatar = profile.CHOICES["avatar"][1][user["avatar"]].split()[0]
    weight, power = user["weight_kg"], user["ftp_w"]
    stats = []
    if power:
        stats.append(f"{power} W FTP")
    if weight:
        stats.append(f"{weight * 2.20462262:.1f} lb" if user["units"] == "imperial" else f"{weight:g} kg")
    if power and weight:
        stats.append(f"{power / weight:.2f} W/kg")
    place = ", ".join(filter(None, (user["region"], user["country"])))
    return f'<p class="stats">{esc(avatar)} {esc(" · ".join(stats) or "Rider profile")}</p><p>{esc(place)}</p>'


def edit_profile(csrf, values, errors):
    def field(key, label, kind="text", attrs='maxlength="80"'):
        value = values[key]
        return _field(key, label, kind, "" if value is None else str(value), errors,
                      attrs=attrs, required=key == "display_name")

    fields = field("display_name", "Display name", attrs='maxlength="40" autocomplete="nickname"')
    for key, (label, low, high) in profile.NUMBERS.items():
        step = "0.1" if key == "weight_kg" else "1"
        fields += field(key, label, "number", f'min="{low}" max="{high}" step="{step}"')
    for key, label in profile.PLACES.items():
        fields += field(key, label)
    for key, (label, options) in profile.CHOICES.items():
        fields += f'<label for="{key}">{esc(label)}</label><select name="{key}" id="{key}">'
        for value, text in options.items():
            selected = " selected" if value == values[key] else ""
            fields += f'<option value="{esc(value)}"{selected}>{esc(text)}</option>'
        fields += "</select>"
        if key in errors:
            fields += f'<p class="error">{esc(errors[key])}</p>'
    return layout("Rider profile", f"""<h1>Rider profile</h1>
<p class="dim">Only your display name is required. Clear an optional field to remove it.
Enter measurements in kg and cm regardless of display units.</p>
<form method="post" action="/account/profile" novalidate>
<input type="hidden" name="csrf" value="{esc(csrf)}">{fields}
<button>Save profile</button></form><p class="foot"><a href="/account">Cancel</a></p>""")


ACTIONS = {
    "email": ("Change email address", "Open the link in the new inbox using this browser. Other devices will be logged out.", "Send confirmation link"),
    "export": ("Download account data", "The JSON file contains your profile, connected accounts, devices and security history. Keep it private.", "Download JSON"),
    "delete": ("Delete account", "Permanently remove your online profile, logins and security history. Local rides stay on your computer. This cannot be undone.", "Delete my account"),
}


def account_action(csrf, user, action, error=""):
    title, description, label = ACTIONS[action]
    fields = ""
    if action == "email":
        fields = _field("email", "New email address", "email", "", {}, attrs='maxlength="254"')
    elif action == "delete":
        fields = _field("confirm", "Type DELETE to confirm", "text", "", {}, attrs='autocomplete="off"')
    proof = _password_field(user, {}) or ('<p>First <a href="/account/security">confirm with your provider</a> '
                                          'on the security page, then return here within five minutes.</p>')
    return layout(title, f"""<h1>{esc(title)}</h1><p>{esc(description)}</p>
{_notice({"form": error})}
{_post("/account/" + action, csrf, label, fields + proof, quiet=False)}
<p class="foot"><a href="/account">Back to account</a></p>""")


def confirm_email_change(csrf, token, email):
    fields = f'<input type="hidden" name="token" value="{esc(token)}">'
    return layout("Confirm email", f"""<h1>Confirm email change</h1>
<p>Use {esc(email)} for this account and log out every other device?</p>
{_post("/account/email/confirm", csrf, "Confirm email change", fields, quiet=False)}
<p class="foot"><a href="/account">Cancel</a></p>""")


# ------------------------------------------------------------------- admin --
def _admin_nav(admin) -> str:
    return (f'<p class="dim">Administrator: {esc(admin["display_name"])} (acct-{int(admin["id"])}) · '
            '<a href="/admin">Find an account</a> · <a href="/account">Your account</a></p>')


def admin_search(admin, q: str, rows) -> str:
    found = "".join(
        f'<tr><td><a href="/admin/accounts/{int(r["id"])}">acct-{int(r["id"])}</a></td><td>{esc(r["display_name"])}</td>'
        f'<td>{esc(r["email"])}</td><td>{when(r["created_at"])}</td>'
        f'<td>{"<b class=danger>disabled</b>" if r["disabled_at"] else ("unconfirmed" if not r["email_verified_at"] else "active")}'
        f'{" · two-step" if r["totp_enabled_at"] else ""}</td></tr>' for r in rows)
    table = (f'<table><thead><tr><th>Id</th><th>Name</th><th>Email</th><th>Created</th><th>State</th></tr></thead>'
             f'<tbody>{found}</tbody></table>' if found else
             (f'<p class="dim">No account matches “{esc(q)}”.</p>' if q else ""))
    return layout("Accounts admin", f"""<h1>Accounts</h1>
{_admin_nav(admin)}
<form method="get" action="/admin" class="row">
<label for="q">Email, account id (acct-12) or name</label>
<input id="q" name="q" type="text" value="{esc(q)}" maxlength="254" spellcheck="false" autofocus>
<button class="quiet">Find</button></form>
{table}""", wide=True)


def admin_account(csrf: str, admin, user, sessions, apps, events, identities, codes_left: int,
                  note: str = "", errors: dict | None = None) -> str:
    e = errors or {}
    uid = int(user["id"])
    url = f"/admin/accounts/{uid}"
    reason = '<label for="reason">Reason (shown in the log)</label><input id="reason" name="reason" type="text" maxlength="200">'
    if user["disabled_at"]:
        state = (f'<p class="notice">Disabled {when(user["disabled_at"])}'
                 f'{": " + esc(user["disabled_reason"]) if user["disabled_reason"] else ""}.</p>'
                 + _post(url + "/enable", csrf, "Enable the account again", quiet=False))
    else:
        state = ('<p>Active. Disabling ends its logins and disconnects its apps; it can\'t log in until enabled again.</p>'
                 f'<form method="post" action="{url}/disable"><input type="hidden" name="csrf" value="{esc(csrf)}">'
                 f'{reason}<button class="danger-button">Disable the account</button></form>')
    stats = []
    for key, label, unit in (("ftp_w", "FTP", " W"), ("weight_kg", "Weight", " kg"), ("country", "Country", ""),
                             ("region", "Region", "")):
        if user[key]:
            stats.append(f"{label} {esc(user[key])}{unit}")
    linked = ", ".join(f'{esc(i["provider"].title())} ({esc(i["email"])})' for i in identities) or "none"
    devices = "".join(
        f'<li><b>{esc(browser(x["user_agent"]))}</b><br><span class="dim">Logged in {when(x["created_at"])}'
        f'{" from " + esc(x["ip"]) if x["ip"] else ""}; last seen {when(x["last_seen_at"])}</span></li>' for x in sessions)
    connected = "".join(
        f'<li><b>{esc(a["label"] or a["app"])}</b><br><span class="dim">Connected {when(a["created_at"])}; '
        f'{"last used " + when(a["last_used_at"]) if a["last_used_at"] else "not used yet"}; until {when(a["expires_at"])}</span>'
        + _post(url + "/apps", csrf, "Revoke", f'<input type="hidden" name="id" value="{int(a["id"])}">') + "</li>"
        for a in apps)
    log = "".join(
        f'<li>{esc(EVENTS.get(x["kind"], x["kind"]))}{" (" + esc(x["detail"]) + ")" if x["detail"] else ""}'
        f'{" <b>by " + esc(x["actor"]) + "</b>" if x["actor"] else ""}<br>'
        f'<span class="dim">{when(x["at"])}{" · " + esc(browser(x["user_agent"])) if x["user_agent"] else ""}'
        f'{" · " + esc(x["ip"]) if x["ip"] else ""}</span></li>' for x in events)
    if user["totp_enabled_at"]:
        two_step = (f'<p>On since {when(user["totp_enabled_at"])}. Recovery codes left: {int(codes_left)}.</p>'
                    f'<form method="post" action="{url}/two-step"><input type="hidden" name="csrf" value="{esc(csrf)}">'
                    + _field("confirm_email", "To turn it off, type the account's email address", "email", "", e, "",
                             'autocomplete="off" maxlength="254" spellcheck="false"')
                    + '<button class="danger-button">Reset two-step login</button></form>')
    else:
        two_step = '<p class="dim">Off.</p>'
    return layout(f"acct-{uid}", f"""<h1>{esc(user["display_name"])} <span class="dim">acct-{uid}</span></h1>
{_admin_nav(admin)}
{f'<p class="ok" role="status">{esc(note)}</p>' if note else ''}{_notice(e)}
<dl class="facts"><dt>Email</dt><dd>{esc(user["email"])} ({"confirmed " + when(user["email_verified_at"]) if user["email_verified_at"] else "not confirmed"})</dd>
<dt>Created</dt><dd>{when(user["created_at"])}</dd>
<dt>Password</dt><dd>{"set" if user["password_hash"] else "none (signs in through a provider)"}{" · must change (breached)" if user["must_change_password"] else ""}</dd>
<dt>Signs in with</dt><dd>{linked}</dd>
<dt>Rider</dt><dd>{" · ".join(stats) or '<span class="dim">no profile numbers</span>'}</dd></dl>
<h2>Account</h2>
{state}
<h2>Two-step login</h2>
{two_step}
<h2>Devices ({len(sessions)})</h2>
<ul class="list">{devices or '<li class="dim">Not logged in anywhere.</li>'}</ul>
{_post(url + "/logout", csrf, "Log out on every device") if sessions else ""}
<h2>Apps ({len(apps)})</h2>
<ul class="list">{connected or '<li class="dim">None connected.</li>'}</ul>
{_post(url + "/apps", csrf, "Revoke every app", '<input type="hidden" name="id" value="all">') if apps else ""}
<h2>Security log</h2>
<p class="dim">What the rider sees on their security page. Administrators' changes show there as
“An administrator …”.</p>
<ul class="list">{log or '<li class="dim">Nothing yet.</li>'}</ul>
<p class="foot"><a href="/admin">Find another account</a></p>""", wide=True)


def admin_denied(title: str, text: str) -> str:
    return layout(title, f"<h1>{esc(title)}</h1>\n<p>{esc(text)}</p>\n<p class=\"foot\"><a href=\"/account\">Back to your account</a></p>")
