"""The pages of the accounts service. Plain HTML: every value that came from a rider goes
through ``esc``. The one script (static/accounts.js) adds the "Show password" box; every
page works without it.

Every text comes from simbici/locales/<lang>.json (``tr``) in the language of the request
(simbici/i18n.py's middleware). Texts with markup (links, bold) keep it in the locale file;
the values put into them are escaped first (``h``)."""
from __future__ import annotations

import time
from html import escape as esc
from urllib.parse import urlencode

from ..i18n import current_language, tr
from . import profile
from .passwords import MAX_LENGTH, MIN_LENGTH


def h(key: str, **params) -> str:
    """A text with markup from the locale file, its {placeholders} filled with escaped values."""
    return tr(key, **{k: esc(str(v)) for k, v in params.items()})


def s(key: str, **params) -> str:
    """A plain text, escaped."""
    return esc(tr(key, **params))


def layout(title: str, body: str, wide: bool = False) -> str:
    return f"""<!DOCTYPE html>
<html lang="{current_language()}"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>{esc(title)} · simbici</title><link rel="stylesheet" href="/static/accounts.css">
<script src="/static/accounts.js" defer></script></head>
<body data-show-password="{s('accounts.show_password')}" data-show-passwords="{s('accounts.show_passwords')}">
<main{' class="wide"' if wide else ''}><p class="brand">sim<span>bici</span></p>
{body}
<footer class="foot"><a href="/terms">{s("accounts.legal.terms")}</a> · <a href="/privacy">{s("accounts.legal.privacy")}</a></footer>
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
    """Links to sign in through Google or Microsoft, when the service has them set up.
    ``verb``: "signup" or "login"."""
    if not providers:
        return ""
    links = "".join(f'<a class="provider" href="/login/{esc(p.key)}">{h(f"accounts.providers.{verb}", provider=p.name)}</a>'
                    for p in providers)
    return (f'<div class="providers"><p class="or">{s("accounts.providers.or")}</p>{links}'
            f'<p class="hint">{tr("accounts.providers.terms")}</p></div>')


def _hint(hint: str) -> str:
    """A note that this page was opened at another address than the service's own."""
    return f'<p class="notice" role="note">{esc(hint)}</p>' if hint else ""


def _password_hint() -> str:
    return tr("accounts.password.hint", min=MIN_LENGTH)


def signup(csrf: str, values: dict | None = None, errors: dict | None = None, providers=(), hint: str = "") -> str:
    v, e = values or {}, errors or {}
    return layout(tr("accounts.signup.title"), f"""<h1>{s("accounts.signup.title")}</h1>
<p class="dim">{s("accounts.signup.lead")}</p>
{_hint(hint)}
{f'<p class="notice" role="alert">{esc(e["form"])}</p>' if e.get("form") else ''}
<form method="post" action="/signup" novalidate>
<input type="hidden" name="csrf" value="{esc(csrf)}">
<div class="trap" aria-hidden="true"><label for="website">{s("accounts.signup.trap")}</label>
<input id="website" name="website" type="text" tabindex="-1" autocomplete="off"></div>
{_field("name", tr("accounts.field.name"), "text", v.get("name", ""), e, tr("accounts.signup.name_hint"), 'autocomplete="nickname" maxlength="40"')}
{_field("email", tr("accounts.field.email"), "email", v.get("email", ""), e, "", 'autocomplete="email" maxlength="254" spellcheck="false"')}
{_field("password", tr("accounts.field.password"), "password", "", e, _password_hint(),
        f'autocomplete="new-password" minlength="{MIN_LENGTH}" maxlength="{MAX_LENGTH}"')}
{_field("password2", tr("accounts.field.password2"), "password", "", e, "",
        f'autocomplete="new-password" minlength="{MIN_LENGTH}" maxlength="{MAX_LENGTH}"')}
<label class="check" for="terms"><input id="terms" name="terms" type="checkbox" value="yes" required
{' aria-invalid=true' if e.get("terms") else ''}>
<span>{tr("accounts.signup.agree")}</span></label>
{f'<p class="error">{esc(e["terms"])}</p>' if e.get("terms") else ''}
<button>{s("accounts.signup.submit")}</button>
</form>
{_providers(providers, "signup")}
<p class="foot">{tr("accounts.signup.have_account")}</p>""")


def sent(origin: str = "", hint: str = "") -> str:
    where = " " + h("accounts.sent.opens_at", origin=origin) if origin else ""
    return layout(tr("accounts.inbox.title"), f"""<h1>{s("accounts.inbox.title")}</h1>
<p>{s("accounts.sent.text")}{where}</p>
{_hint(hint)}
<p class="dim">{tr("accounts.sent.nothing")}</p>""")


def confirm(csrf: str, token: str) -> str:
    return layout(tr("accounts.confirm.title"), f"""<h1>{s("accounts.confirm.title")}</h1>
<p>{s("accounts.confirm.text")}</p>
<form method="post" action="/verify">
<input type="hidden" name="csrf" value="{esc(csrf)}"><input type="hidden" name="token" value="{esc(token)}">
<button>{s("accounts.confirm.submit")}</button></form>""")


def verified(name: str) -> str:
    return layout(tr("accounts.verified.title"), f"""<h1>{s("accounts.verified.title")}</h1>
<p>{s("accounts.verified.text", name=name)}</p>
<p><a href="/login">{s("accounts.login.submit")}</a></p>""")


def bad_link(kind: str = "confirm", origin: str = "", hint: str = "") -> str:
    """``origin``: the service's public address (its emailed links open there)."""
    title = tr("accounts.bad_link.title")
    if kind == "reset":
        return layout(title, f"<h1>{esc(title)}</h1>\n<p>{tr('accounts.bad_link.reset')}</p>{_hint(hint)}")
    if kind in ("invite", "email"):
        return layout(title, f"<h1>{esc(title)}</h1>\n<p>{s('accounts.bad_link.admin')}</p>")
    at = " " + h("accounts.bad_link.at", origin=origin) if origin else ""
    signup_url = f"{esc(origin)}/signup" if origin else "/signup"
    text = tr("accounts.bad_link.confirm", at=at)
    loop = ""
    if any(x in origin for x in ("://127.0.0.1", "://localhost", "://[::1]")):
        loop = f"<p>{h('accounts.bad_link.loopback', origin=origin)}</p>"
    return layout(title, f"""<h1>{esc(title)}</h1>
<p>{text}</p>{loop}{_hint(hint)}
<p>{tr("accounts.bad_link.again", url=signup_url)}</p>""")


def _new_password_fields(errors: dict) -> str:
    attrs = f'autocomplete="new-password" minlength="{MIN_LENGTH}" maxlength="{MAX_LENGTH}"'
    return (_field("password", tr("accounts.field.new_password"), "password", "", errors, _password_hint(), attrs)
            + _field("password2", tr("accounts.field.new_password2"), "password", "", errors, "", attrs))


def _notice(errors: dict) -> str:
    return f'<p class="notice" role="alert">{esc(errors["form"])}</p>' if errors.get("form") else ""


def login(csrf: str, email: str = "", errors: dict | None = None, providers=()) -> str:
    e = errors or {}
    return layout(tr("accounts.login.title"), f"""<h1>{s("accounts.login.title")}</h1>
{_notice(e)}
<form method="post" action="/login" novalidate>
<input type="hidden" name="csrf" value="{esc(csrf)}">
{_field("email", tr("accounts.field.email"), "email", email, e, "", 'autocomplete="username" maxlength="254" spellcheck="false"')}
{_field("password", tr("accounts.field.password"), "password", "", e, "", f'autocomplete="current-password" maxlength="{MAX_LENGTH}"')}
<button>{s("accounts.login.submit")}</button>
</form>
{_providers(providers, "login")}
<p class="foot">{tr("accounts.login.foot")}</p>""")


def login_code(csrf: str, errors: dict | None = None) -> str:
    e = errors or {}
    return layout(tr("accounts.code.title"), f"""<h1>{s("accounts.code.title")}</h1>
<p class="dim">{s("accounts.code.lead")}</p>
{_notice(e)}
<form method="post" action="/login/code" novalidate>
<input type="hidden" name="csrf" value="{esc(csrf)}">
{_field("code", tr("accounts.field.code"), "text", "", e, tr("accounts.code.hint"),
        'autocomplete="one-time-code" inputmode="text" maxlength="20" spellcheck="false" autofocus')}
<button>{s("accounts.login.submit")}</button>
</form>
<p class="foot"><a href="/login">{s("accounts.code.again")}</a></p>""")


def account(csrf: str, user, note: str = "", apps=(), ride_overview="") -> str:
    avatar = tr(f"accounts.profile.avatar.{user['avatar']}").split()[0]
    place = ", ".join(filter(None, (user["region"], user["country"])))
    complete = sum(bool(user[k]) for k in ("display_name", "weight_kg", "ftp_w", "height_cm", "max_hr"))
    synced = max((a["synced_at"] or 0 for a in apps), default=0)
    latest = esc(when(synced)) if synced else s("accounts.dash.never")
    location = s("accounts.dash.shared" if user["sync_location"] else "accounts.dash.private")
    grant_count = sum(a["can_sync"] for a in apps)
    return layout(tr("accounts.account.title"), f"""
{f'<p class="ok" role="status">{esc(note)}</p>' if note else ''}
<header class="rider-head">
<div class="rider-icon" aria-hidden="true">{esc(avatar)}</div>
<div><h1>{esc(user["display_name"])}</h1><span class="dim">{esc(user["email"])}</span>
<div>{esc(place)}</div></div>
<a class="edit-rider" href="/account/profile">{s("accounts.account.edit_profile")}</a>
</header>
{rider_stats(user)}
{ride_overview}
<div class="dash">
<section><h2>{s("accounts.profile.title")}</h2>
<svg class="jersey" viewBox="0 0 100 90" role="img" aria-label="{s('accounts.dash.jersey')}">
<path fill="{esc(user["jersey_color"])}" stroke="#abb9cb" d="M33 5Q50 23 67 5L85 12L99 38L79 48L75 40V86H25V40L21 48L1 38L15 12Z"/>
<path d="M25 55H75M50 16V86" stroke="#fff" opacity=".55" stroke-width="3"/></svg>
<p>{s("accounts.dash.progress", count=complete)}</p>
<progress value="{complete}" max="5"></progress>
<p class="hint">{s("accounts.dash.jersey")} · {esc(user["jersey_color"])}</p>
</section>
<section><h2>{s("accounts.dash.connections")}</h2>
<p>{s("accounts.dash.apps", count=len(apps), grants=grant_count)}</p>
<p class="dim">{s("accounts.dash.last")} · {latest}</p>
<p>{location}</p><a href="/account/security">{s("accounts.dash.manage")}</a></section>
<section><h2>{s("accounts.account.settings")}</h2>
<p><a href="/account/email">{s("accounts.actions.email.title")}</a></p>
<p><a href="/account/security">{s("accounts.account.security_link")}</a></p>
<p><a href="/account/export">{s("accounts.actions.export.title")}</a></p>
<p><a class="danger" href="/account/erase">{s("accounts.actions.erase.title")}</a></p>
<a class="danger" href="/account/delete">{s("accounts.actions.delete.title")}</a></section>
<section><h2>{s("accounts.dash.sessions")}</h2>
{_post("/logout", csrf, tr("accounts.account.log_out"))}
{_post("/logout/everywhere", csrf, tr("accounts.security.log_out_all"))}
</section></div>""", wide=True)


def change_password(csrf: str, errors: dict | None = None, forced: bool = False) -> str:
    e = errors or {}
    why = f'<p class="notice" role="alert">{s("accounts.password.breached")}</p>' if forced else ""
    return layout(tr("accounts.password.title"), f"""<h1>{s("accounts.password.title")}</h1>
{why}{_notice(e)}
<form method="post" action="/account/password" novalidate>
<input type="hidden" name="csrf" value="{esc(csrf)}">
{_field("current", tr("accounts.field.current_password"), "password", "", e, "", f'autocomplete="current-password" maxlength="{MAX_LENGTH}"')}
{_new_password_fields(e)}
<button>{s("accounts.password.title")}</button>
</form>
<p class="foot"><a href="/account/security">{s("accounts.security.back")}</a></p>""")


def no_password(providers: str) -> str:
    return layout(tr("accounts.field.password"), f"""<h1>{s("accounts.no_password.title")}</h1>
<p>{h("accounts.no_password.text", providers=providers)}</p>
<p class="foot"><a href="/account/security">{s("accounts.security.back")}</a></p>""")


# ---------------------------------------------------------------- security --
# Security log entries: accounts.events.<kind> in the locale files.
EVENTS = ("signup", "email_confirmed", "login", "login_failed", "new_device", "logout", "logout_all", "session_ended",
          "password_changed", "reset_requested", "password_reset", "breached_password", "2fa_on", "2fa_off",
          "2fa_failed", "recovery_used", "recovery_new", "provider_linked", "provider_unlinked", "reauth",
          "app_connected", "app_revoked", "email_changed", "export", "server_signin", "admin_disabled",
          "admin_enabled", "admin_logout_all", "admin_app_revoked", "admin_2fa_reset", "admin_action",
          "admin_invited", "admin_confirm_sent", "admin_email_confirmed", "admin_email_change", "admin_granted",
          "admin_revoked", "invite_accepted")


def event_text(kind: str) -> str:
    return tr(f"accounts.events.{kind}") if kind in EVENTS else kind


def when(ts) -> str:
    t = time.gmtime(ts)
    month = tr("accounts.months").split()[t.tm_mon - 1]
    return tr("accounts.when", day=f"{t.tm_mday:02d}", month=month, year=t.tm_year, time=time.strftime("%H:%M", t))


def browser(user_agent: str) -> str:
    """A browser's own description of itself, shortened to something a person recognises."""
    ua = user_agent or ""
    name = next((label for mark, label in (("Edg/", "Edge"), ("OPR/", "Opera"), ("Firefox/", "Firefox"), ("Chrome/", "Chrome"),
                                           ("Safari/", "Safari"), ("curl/", "curl")) if mark in ua), "")
    system = next((label for mark, label in (("iPhone", "iPhone"), ("iPad", "iPad"), ("Android", "Android"), ("Windows", "Windows"),
                                             ("Mac OS X", "macOS"), ("Linux", "Linux")) if mark in ua), "")
    if name and system:
        return tr("accounts.browser.on", browser=name, system=system)
    return name or system or tr("accounts.browser.unknown")


def _post(action: str, csrf: str, label: str, fields: str = "", quiet: bool = True) -> str:
    return (f'<form method="post" action="{action}"><input type="hidden" name="csrf" value="{esc(csrf)}">{fields}'
            f'<button{" class=quiet" if quiet else ""}>{esc(label)}</button></form>')


def _password_field(user, errors: dict) -> str:
    """Asked again before anything that changes how the account is protected."""
    if not user["password_hash"]:
        return ""
    return _field("current", tr("accounts.field.your_password"), "password", "", errors, "",
                  f'autocomplete="current-password" maxlength="{MAX_LENGTH}"')


def _app_line(a) -> str:
    used = tr("accounts.apps.last_used", when=when(a["last_used_at"])) if a["last_used_at"] else tr("accounts.apps.not_used")
    return esc(tr("accounts.apps.line", connected=when(a["created_at"]), used=used, until=when(a["expires_at"])))


def _session_line(x) -> str:
    key = "accounts.devices.line_ip" if x["ip"] else "accounts.devices.line"
    return esc(tr(key, created=when(x["created_at"]), ip=x["ip"] or "", seen=when(x["last_seen_at"])))


def security(csrf: str, user, sessions, current_session: int, events, identities, providers, codes_left: int,
             note: str = "", errors: dict | None = None, apps=()) -> str:
    e = errors or {}
    linked = {i["provider"]: i for i in identities}
    has_password = bool(user["password_hash"])
    if user["totp_enabled_at"]:
        code = _field("code", tr("accounts.security.code_label"), "text", "", e, "",
                      'autocomplete="one-time-code" maxlength="20" spellcheck="false"')
        two_step = f"""<p>{h("accounts.security.two_step_on", since=when(user["totp_enabled_at"]), left=codes_left)}</p>
<form method="post" action="/account/2fa/codes"><input type="hidden" name="csrf" value="{esc(csrf)}">
{code}<button class="quiet">{s("accounts.security.new_codes")}</button></form>
<form method="post" action="/account/2fa/disable"><input type="hidden" name="csrf" value="{esc(csrf)}">
{_password_field(user, e)}{code.replace('id="code"', 'id="code-off"').replace('for="code"', 'for="code-off"')}
<button class="quiet">{s("accounts.security.two_step_turn_off")}</button></form>"""
    else:
        two_step = f"""<p class="dim">{s("accounts.security.two_step_off")}</p>
<form method="post" action="/account/2fa/start"><input type="hidden" name="csrf" value="{esc(csrf)}">
{_password_field(user, e)}<button class="quiet">{s("accounts.security.two_step_set_up")}</button></form>"""
    connect = ""
    for p in providers:
        if p.key in linked:
            connect += (f'<p>{s("accounts.security.provider_connected", provider=p.name, email=linked[p.key]["email"])}</p>'
                        + _post(f"/account/disconnect/{esc(p.key)}", csrf, tr("accounts.security.disconnect", provider=p.name),
                                _password_field(user, {})))
        else:
            connect += _post(f"/account/connect/{esc(p.key)}", csrf, tr("accounts.security.connect", provider=p.name),
                             _password_field(user, {}))
    for key, i in linked.items():                       # connected earlier, the provider no longer set up
        if key not in {p.key for p in providers}:
            connect += f'<p class="dim">{s("accounts.security.provider_connected", provider=key.title(), email=i["email"])}</p>'
    reauth = ""
    if not has_password:                                # nothing to type: a fresh sign-in at the provider instead
        reauth = (f'<p class="dim">{s("accounts.security.reauth")}</p>'
                  + "".join(_post(f"/account/confirm/{esc(p.key)}", csrf, tr("accounts.security.confirm_with", provider=p.name))
                            for p in providers if p.key in linked))
    devices = "".join(
        f'<li><b>{esc(browser(x["user_agent"]))}</b>{" " + s("accounts.devices.this") if x["id"] == current_session else ""}<br>'
        f'<span class="dim">{_session_line(x)}</span>'
        + ("" if x["id"] == current_session else
           _post("/account/sessions/end", csrf, tr("accounts.devices.log_out"), f'<input type="hidden" name="id" value="{x["id"]}">'))
        + "</li>" for x in sessions)
    connected = "".join(
        f'<li><b>{esc(a["label"] or a["app"])}</b><br>'
        f'<span class="dim">{_app_line(a)}</span>'
        + (f'<p>{s("accounts.dash.enabled")}</p>' if a["can_sync"] else "")
        + (f'<p>{s("accounts.rides.with_gps" if a["gps_allowed"] else "accounts.rides.no_gps")}</p>'
           if a["can_upload"] else "")
        + (f'<p>{s("accounts.progress.title")}</p>' if a["progress_allowed"] else "")
        + _post("/account/apps/revoke", csrf, tr("accounts.apps.revoke"), f'<input type="hidden" name="id" value="{int(a["id"])}">')
        + "</li>" for a in apps)
    log = "".join(
        f'<li>{esc(event_text(x["kind"]))}{" (" + esc(x["detail"]) + ")" if x["detail"] else ""}<br>'
        f'<span class="dim">{when(x["at"])} · {s("accounts.security.by_admin") if x["actor"] else esc(browser(x["user_agent"]))}'
        f'{" · " + esc(x["ip"]) if x["ip"] else ""}</span></li>'
        for x in events)
    password = (f'<a href="/account/password">{s("accounts.password.title")}</a>' if has_password
                else tr("accounts.security.no_password"))
    return layout(tr("accounts.security.title"), f"""<h1>{s("accounts.security.title")}</h1>
{f'<p class="ok" role="status">{esc(note)}</p>' if note else ''}{_notice(e)}
<h2>{s("accounts.field.password")}</h2>
<p>{password}</p>
{reauth}
<h2>{s("accounts.security.two_step")}</h2>
{two_step}
{f'<h2>{s("accounts.security.connected_accounts")}</h2>{connect}' if connect else ""}
<h2>{s("accounts.devices.title")}</h2>
<ul class="list">{devices}</ul>
{_post("/logout/everywhere", csrf, tr("accounts.security.log_out_all"))}
<h2>{s("accounts.apps.title")}</h2>
<p class="dim">{s("accounts.apps.lead")}</p>
<ul class="list">{connected or f'<li class="dim">{s("accounts.apps.none")}</li>'}</ul>
<h2>{s("accounts.security.recent")}</h2>
<ul class="list">{log or f'<li class="dim">{s("accounts.security.nothing_yet")}</li>'}</ul>
<p class="foot"><a href="/account">{s("accounts.account.back")}</a></p>""")


def _decision_forms(hidden: str, allow: str, extra: str = "") -> str:
    return (f'<form method="post" action="/connect/simbici">{hidden}<input type="hidden" name="decision" value="allow">{extra}\n'
            f'<button>{esc(allow)}</button></form>\n'
            f'<form method="post" action="/connect/simbici">{hidden}<input type="hidden" name="decision" value="deny">\n'
            f'<button class="quiet">{s("accounts.cancel")}</button></form>')


def connect_app(csrf: str, user, redirect_uri: str, state: str, port) -> str:
    hidden = (f'<input type="hidden" name="csrf" value="{esc(csrf)}">'
              f'<input type="hidden" name="redirect_uri" value="{esc(redirect_uri)}">'
              f'<input type="hidden" name="state" value="{esc(state)}">')
    grant = ('<label class="check"><input type="checkbox" name="profile_sync" value="yes">'
             + s("accounts.dash.grant") + "</label>"
             + '<label class="check"><input type="checkbox" name="activities" value="yes">'
             + s("accounts.rides.allow") + "</label>"
             + '<label class="check"><input type="checkbox" name="gps" value="yes">'
             + s("accounts.rides.gps") + "</label>"
             + '<label class="check"><input type="checkbox" name="progress" value="yes">'
             + s("accounts.progress.permission") + "</label>")
    return layout(tr("accounts.connect_app.title"), f"""<h1>{s("accounts.connect_app.title")}</h1>
<p>{h("accounts.connect_app.ask", port=int(port), name=user["display_name"])}</p>
<p>{tr("accounts.connect_app.sees")}</p>
<p class="dim">{s("accounts.connect_app.only")}</p>
{_decision_forms(hidden, tr("accounts.connect_app.approve"), grant)}""")


def connect_server(csrf: str, user, redirect_uri: str, state: str, host: str) -> str:
    hidden = (f'<input type="hidden" name="csrf" value="{esc(csrf)}">'
              f'<input type="hidden" name="redirect_uri" value="{esc(redirect_uri)}">'
              f'<input type="hidden" name="state" value="{esc(state)}">')
    return layout(tr("accounts.connect_server.title"), f"""<h1>{s("accounts.connect_server.heading", host=host)}</h1>
<p>{h("accounts.connect_server.ask", host=host, name=user["display_name"])}</p>
<p>{s("accounts.connect_server.sees")}</p>
<p class="dim">{s("accounts.connect_server.only")}</p>
{_decision_forms(hidden, tr("accounts.connect_server.submit"))}""")


def log_in_again(csrf: str, next_path: str, why: str) -> str:
    """A change that needs a recent login (admin pages, race server sign-in): log in again."""
    return layout(tr("accounts.again.title"), f"""<h1>{s("accounts.again.title")}</h1>
<p>{esc(why)}</p>
<form method="post" action="/login/again"><input type="hidden" name="csrf" value="{esc(csrf)}">
<input type="hidden" name="next" value="{esc(next_path)}"><button>{s("accounts.again.title")}</button></form>
<p class="foot"><a href="/account">{s("accounts.account.back")}</a></p>""")


def totp_setup(csrf: str, secret_grouped: str, uri: str, proof: str, errors: dict | None = None) -> str:
    e = errors or {}
    return layout(tr("accounts.totp.title"), f"""<h1>{s("accounts.totp.title")}</h1>
<p>{h("accounts.totp.step1", uri=uri)}</p>
<p>{s("accounts.totp.account")} <b>simbici</b><br>{s("accounts.totp.key")} <code class="key">{esc(secret_grouped)}</code><br>
<span class="dim">{s("accounts.totp.kind")}</span></p>
<p>{s("accounts.totp.step2")}</p>
{_notice(e)}
<form method="post" action="/account/2fa/confirm" novalidate>
<input type="hidden" name="setup" value="{esc(proof)}">
<input type="hidden" name="csrf" value="{esc(csrf)}">
{_field("code", tr("accounts.field.code"), "text", "", e, "", 'autocomplete="one-time-code" inputmode="numeric" maxlength="7" autofocus')}
<button>{s("accounts.totp.submit")}</button>
</form>
<p class="foot"><a href="/account/security">{s("accounts.cancel")}</a></p>""")


def recovery_codes(codes: list, first: bool) -> str:
    return layout(tr("accounts.recovery.title"), f"""<h1>{s("accounts.recovery.first" if first else "accounts.recovery.new")}</h1>
<p>{tr("accounts.recovery.text")}{'' if first else ' ' + s("accounts.recovery.old")}</p>
<pre class="codes">{esc(chr(10).join(codes))}</pre>
<p><a href="/account/security">{s("accounts.recovery.saved")}</a></p>""")


def provider_go(name: str, url: str, again: bool = False) -> str:
    go = f'<p><a class="provider" href="{esc(url)}">{s("accounts.provider_go.continue", provider=name)}</a></p>'
    cancel = f'<p class="foot"><a href="/account/security">{s("accounts.cancel")}</a></p>'
    if again:
        return layout(tr("accounts.provider_go.again_title"), f"""<h1>{s("accounts.provider_go.again_title")}</h1>
<p>{s("accounts.provider_go.again_text", provider=name)}</p>
{go}
{cancel}""")
    return layout(tr("accounts.security.connect", provider=name), f"""<h1>{s("accounts.security.connect", provider=name)}</h1>
<p>{s("accounts.provider_go.text", provider=name)}</p>
{go}
{cancel}""")


def forgot(csrf: str, email: str = "", errors: dict | None = None) -> str:
    e = errors or {}
    return layout(tr("accounts.forgot.title"), f"""<h1>{s("accounts.forgot.title")}</h1>
<p class="dim">{s("accounts.forgot.lead")}</p>
{_notice(e)}
<form method="post" action="/forgot" novalidate>
<input type="hidden" name="csrf" value="{esc(csrf)}">
{_field("email", tr("accounts.field.email"), "email", email, e, "", 'autocomplete="username" maxlength="254" spellcheck="false"')}
<button>{s("accounts.forgot.submit")}</button>
</form>
<p class="foot"><a href="/login">{s("accounts.forgot.back")}</a></p>""")


def forgot_sent() -> str:
    return layout(tr("accounts.inbox.title"), f"""<h1>{s("accounts.inbox.title")}</h1>
<p>{s("accounts.forgot.sent")}</p>
<p class="dim">{tr("accounts.forgot.nothing")}</p>""")


def reset(csrf: str, token: str, errors: dict | None = None) -> str:
    e = errors or {}
    return layout(tr("accounts.reset.title"), f"""<h1>{s("accounts.reset.title")}</h1>
{_notice(e)}
<form method="post" action="/reset" novalidate>
<input type="hidden" name="csrf" value="{esc(csrf)}"><input type="hidden" name="token" value="{esc(token)}">
{_new_password_fields(e)}
<button>{s("accounts.reset.submit")}</button>
</form>""")


def reset_done() -> str:
    return layout(tr("accounts.reset.done_title"), f"""<h1>{s("accounts.reset.done_title")}</h1>
<p>{s("accounts.reset.done_text")}</p>
<p><a href="/login">{s("accounts.login.submit")}</a></p>""")


def message(title: str, text: str) -> str:
    return layout(title, f"<h1>{esc(title)}</h1><p>{esc(text)}</p>")


LEGAL_SECTIONS = {
    "privacy": ("scope", "profile", "body", "sync", "rides", "archive", "community", "racing",
                "security", "access", "services", "controls"),
    "terms": ("service", "account", "safety", "conduct", "content", "others", "availability", "ending"),
}


def legal(kind: str, operator: str, country: str, email: str, updated: str) -> str:
    """The Terms or Privacy page. ``updated``: the terms version, a date (YYYY-MM-DD)."""
    title = tr(f"accounts.legal.{kind}")
    sections = []
    for key in LEGAL_SECTIONS[kind]:
        heading = s(f"accounts.legal.{kind}_sections.{key}.heading")
        body = s(f"accounts.legal.{kind}_sections.{key}.body")
        sections.append(f'<section id="{key}"><h2>{heading}</h2><p>{body}</p></section>')
    parts = [esc(v) for v in (operator, country) if v]
    if email:
        parts.append(f'<a href="mailto:{esc(email)}">{esc(email)}</a>')
    label = s("accounts.legal.operator" if operator else "accounts.legal.location")
    contact = f"<p>{label} · {' · '.join(parts)}</p>\n" if parts else ""
    other = "terms" if kind == "privacy" else "privacy"
    return layout(title, f"""<article class="legal">
<h1>{esc(title)}</h1><p class="dim">{s("accounts.legal.updated", date=updated)}</p>
<nav><a href="#contact">{s("accounts.legal.contact")}</a> · <a href="/{other}">{s(f"accounts.legal.{other}")}</a></nav>
{"".join(sections)}
<section id="contact"><h2>{s("accounts.legal.contact")}</h2>
{contact}<p>{s("accounts.legal.fallback")}</p></section>
<p class="foot"><a href="/signup">{s("accounts.legal.back")}</a></p></article>""", wide=True)


# ----------------------------------------------------------------- emails --
# Written in the language of the request that sends them (the rider's browser).
def verify_email(name: str, link: str) -> tuple[str, str]:
    return tr("mail.verify.subject"), tr("mail.verify.body", name=name, link=link)


def already_registered(base: str) -> tuple[str, str]:
    return tr("mail.already.subject"), tr("mail.already.body", base=base)


def password_reset(name: str, link: str) -> tuple[str, str]:
    return tr("mail.reset.subject"), tr("mail.reset.body", name=name, link=link)


def password_changed(name: str, base: str) -> tuple[str, str]:
    return tr("mail.password_changed.subject"), tr("mail.password_changed.body", name=name, base=base)


def new_login(name: str, what: str, at: str, ip: str, base: str) -> tuple[str, str]:
    where = "\n  " + tr("mail.new_login.from", ip=ip) if ip else ""
    return tr("mail.new_login.subject"), tr("mail.new_login.body", name=name, what=what, at=at, where=where, base=base)


def two_step_changed(name: str, on: bool, base: str) -> tuple[str, str]:
    state = "on" if on else "off"
    return tr(f"mail.two_step.subject_{state}"), tr(f"mail.two_step.body_{state}", name=name, base=base)


def recovery_code_used(name: str, left: int, base: str) -> tuple[str, str]:
    return tr("mail.recovery_used.subject"), tr("mail.recovery_used.body", name=name, count=left, base=base)


def provider_changed(name: str, provider: str, connected: bool, base: str) -> tuple[str, str]:
    did = "connected" if connected else "disconnected"
    return (tr(f"mail.provider.subject_{did}", provider=provider),
            tr(f"mail.provider.body_{did}", name=name, provider=provider, base=base))


def breached_password(name: str, base: str) -> tuple[str, str]:
    return tr("mail.breached.subject"), tr("mail.breached.body", name=name, base=base)


def account_deleted() -> tuple[str, str]:
    return tr("mail.deleted.subject"), tr("mail.deleted.body")


def email_change(link: str) -> tuple[str, str]:
    return tr("mail.email_change.subject"), tr("mail.email_change.body", link=link)


def email_changed() -> tuple[str, str]:
    return tr("mail.email_changed.subject"), tr("mail.email_changed.body")


def account_disabled() -> tuple[str, str]:
    return tr("mail.disabled.subject"), tr("mail.disabled.body")


def invitation(name: str, link: str) -> tuple[str, str]:
    return tr("mail.invitation.subject"), tr("mail.invitation.body", name=name, link=link)


def admin_email_change(name: str, link: str) -> tuple[str, str]:
    return tr("mail.admin_email_change.subject"), tr("mail.admin_email_change.body", name=name, link=link)


def admin_email_changed() -> tuple[str, str]:
    return tr("mail.admin_email_changed.subject"), tr("mail.admin_email_changed.body")


def admin_deleted_account() -> tuple[str, str]:
    return tr("mail.admin_deleted.subject"), tr("mail.admin_deleted.body")


def admin_role_changed(name: str, on: bool, base: str) -> tuple[str, str]:
    state = "on" if on else "off"
    return tr(f"mail.admin_role.subject_{state}"), tr(f"mail.admin_role.body_{state}", name=name, base=base)


def test_email(base: str) -> tuple[str, str]:
    return tr("mail.test.subject"), tr("mail.test.body", base=base)


def welcome(csrf: str, token: str, email: str, values: dict | None = None, errors: dict | None = None) -> str:
    v, e = values or {}, errors or {}
    return layout(tr("accounts.welcome.title"), f"""<h1>{s("accounts.welcome.title")}</h1>
<p>{h("accounts.welcome.lead", email=email)}</p>
{_notice(e)}
<form method="post" action="/welcome" novalidate>
<input type="hidden" name="csrf" value="{esc(csrf)}"><input type="hidden" name="token" value="{esc(token)}">
{_field("name", tr("accounts.field.name"), "text", v.get("name", ""), e, tr("accounts.signup.name_hint"), 'autocomplete="nickname" maxlength="40"')}
{_new_password_fields(e)}
<label class="check" for="terms"><input id="terms" name="terms" type="checkbox" value="yes" required
{' aria-invalid=true' if e.get("terms") else ''}>
<span>{tr("accounts.signup.agree")}</span></label>
{f'<p class="error">{esc(e["terms"])}</p>' if e.get("terms") else ''}
<button>{s("accounts.welcome.submit")}</button>
</form>""")


def confirm_new_email(csrf: str, token: str, email: str) -> str:
    fields = f'<input type="hidden" name="token" value="{esc(token)}">'
    return layout(tr("accounts.new_email.title"), f"""<h1>{s("accounts.new_email.heading")}</h1>
<p>{s("accounts.new_email.text", email=email)}</p>
{_post("/email/new", csrf, tr("accounts.new_email.submit"), fields, quiet=False)}""")


def rider_stats(user):
    weight, power = user["weight_kg"], user["ftp_w"]
    mass = "—"
    if weight:
        mass = f"{weight * 2.20462262:.1f} lb" if user["units"] == "imperial" else f"{weight:g} kg"
    stats = (("ftp", f"{power} W" if power else "—"), ("weight", mass),
             ("ratio", f"{power / weight:.2f} W/kg" if power and weight else "—"),
             ("pulse", f'{user["max_hr"]} bpm' if user["max_hr"] else "—"))
    return '<dl class="rider-metrics">' + "".join(
        f'<div><dt>{s(f"accounts.dash.{key}")}</dt><dd>{esc(value)}</dd></div>' for key, value in stats) + "</dl>"


def edit_profile(csrf, values, errors):
    def field(key, label, kind="text", attrs='maxlength="80"'):
        value = values[key]
        return _field(key, label, kind, "" if value is None else str(value), errors,
                      attrs=attrs, required=key == "display_name")

    fields = field("display_name", tr("accounts.profile.display_name"), attrs='maxlength="40" autocomplete="nickname"')
    for key, (_label, low, high) in profile.NUMBERS.items():
        step = "0.1" if key == "weight_kg" else "1"
        fields += field(key, tr(f"accounts.profile.{key}"), "number", f'min="{low}" max="{high}" step="{step}"')
    for key in profile.PLACES:
        fields += field(key, tr(f"accounts.profile.{key}"))
    for key, (_label, options) in profile.CHOICES.items():
        fields += f'<label for="{key}">{s(f"accounts.profile.{key}.label")}</label><select name="{key}" id="{key}">'
        for value in options:
            selected = " selected" if value == values[key] else ""
            fields += f'<option value="{esc(value)}"{selected}>{s(f"accounts.profile.{key}.{value}")}</option>'
        fields += "</select>"
        if key in errors:
            fields += f'<p class="error">{esc(errors[key])}</p>'
    fields += field("jersey_color", tr("accounts.dash.jersey"), "color", "")
    checked = " checked" if values["sync_location"] else ""
    fields += (f'<label class="check"><input type="checkbox" name="sync_location" value="yes"{checked}>'
               f'{s("accounts.dash.location")}</label><p class="hint">{s("accounts.dash.privacy")}</p>')
    return layout(tr("accounts.profile.title"), f"""<h1>{s("accounts.profile.title")}</h1>
<p class="dim">{s("accounts.profile.lead")}</p>
{_notice(errors)}
<form method="post" action="/account/profile" novalidate>
<input type="hidden" name="revision" value="{int(values['profile_revision'])}">
<input type="hidden" name="csrf" value="{esc(csrf)}">{fields}
<button>{s("accounts.profile.save")}</button></form><p class="foot"><a href="/account">{s("accounts.cancel")}</a></p>""")


ACTIONS = ("email", "export", "delete")      # accounts.actions.<action>.{title,text,submit}


def account_action(csrf, user, action, error=""):
    title = tr(f"accounts.actions.{action}.title")
    fields = ""
    if action == "email":
        fields = _field("email", tr("accounts.actions.email.field"), "email", "", {}, attrs='maxlength="254"')
    elif action in ("delete", "erase"):
        fields = _field("confirm", tr("accounts.actions.delete.field"), "text", "", {}, attrs='autocomplete="off"')
    proof = _password_field(user, {}) or f'<p>{tr("accounts.actions.confirm_provider")}</p>'
    return layout(title, f"""<h1>{esc(title)}</h1><p>{s(f"accounts.actions.{action}.text")}</p>
{_notice({"form": error})}
{_post("/account/" + action, csrf, tr(f"accounts.actions.{action}.submit"), fields + proof, quiet=False)}
<p class="foot"><a href="/account">{s("accounts.account.back_short")}</a></p>""")


def confirm_email_change(csrf, token, email):
    fields = f'<input type="hidden" name="token" value="{esc(token)}">'
    return layout(tr("accounts.email_change.title"), f"""<h1>{s("accounts.email_change.heading")}</h1>
<p>{s("accounts.email_change.text", email=email)}</p>
{_post("/account/email/confirm", csrf, tr("accounts.email_change.heading"), fields, quiet=False)}
<p class="foot"><a href="/account">{s("accounts.cancel")}</a></p>""")


# ------------------------------------------------------------------- admin --
def _admin_nav(admin) -> str:
    return (f'<p class="dim">{s("accounts.admin.who", name=admin["display_name"], id=int(admin["id"]))} · '
            f'<a href="/admin">{s("accounts.admin.heading")}</a> · <a href="/admin/mail">{s("accounts.mail_page.title")}</a> · '
            f'<a href="/account">{s("accounts.admin.your_account")}</a></p>')


def _ok(note: str) -> str:
    return f'<p class="ok" role="status">{esc(note)}</p>' if note else ""


LIST_FILTERS = ("", "unconfirmed", "disabled", "admins", "two_step_on", "two_step_off")   # accounts.admin.only.<key or all>
LIST_SORTS = ("created", "created_old", "last_login")                                    # accounts.admin.sort.<key>


def _options(choices, chosen: str, label) -> str:
    return "".join(f'<option value="{esc(k)}"{" selected" if k == chosen else ""}>{label(k)}</option>' for k in choices)


def _state(r, role: str = "") -> str:
    if r["disabled_at"]:
        state = f'<b class=danger>{s("accounts.admin.state.disabled")}</b>'
    elif not r["email_verified_at"]:
        state = s("accounts.admin.state.invited") if r["invited_at"] else s("accounts.admin.state.unconfirmed")
    else:
        state = s("accounts.admin.state.active")
    if r["totp_enabled_at"]:
        state += " · " + s("accounts.admin.two_step")
    if role:
        state += f' · <b>{s(f"accounts.admin.role.{role}")}</b>'
    return state


def admin_list(csrf: str, admin, q: str, only: str, sort: str, page: int, total: int, per_page: int, rows, roles: dict,
               mail_warning: bool = False, note: str = "", errors: dict | None = None, values: dict | None = None) -> str:
    e, v = errors or {}, values or {}
    found = "".join(
        f'<tr><td><a href="/admin/accounts/{int(r["id"])}">acct-{int(r["id"])}</a></td><td>{esc(r["display_name"])}</td>'
        f'<td>{esc(r["email"])}</td><td>{when(r["created_at"])}</td>'
        f'<td>{when(r["last_login_at"]) if r["last_login_at"] else s("accounts.admin.never")}</td>'
        f'<td>{_state(r, roles.get(r["id"], ""))}</td></tr>' for r in rows)
    head = "".join(f"<th>{s(f'accounts.admin.col.{c}')}</th>" for c in ("id", "name", "email", "created", "last_login", "state"))
    table = (f'<table><thead><tr>{head}</tr></thead><tbody>{found}</tbody></table>' if found else
             f'<p class="dim">{s("accounts.admin.no_match", q=q) if q else s("accounts.admin.no_accounts")}</p>')
    pages_n = max(1, -(-total // per_page))

    def link(n: int, label: str) -> str:
        params = urlencode({k: x for k, x in (("q", q), ("only", only), ("sort", sort), ("page", str(n))) if x})
        return f'<a href="/admin?{esc(params)}">{esc(label)}</a>'
    nav = " · ".join(x for x in (link(page - 1, tr("accounts.admin.previous")) if page > 1 else "",
                                 s("accounts.admin.page_of", page=page, pages=pages_n,
                                   accounts=tr("accounts.admin.count", count=total)),
                                 link(page + 1, tr("accounts.admin.next")) if page < pages_n else "") if x)
    warning = (f'<p class="notice" role="alert">{s("accounts.admin.local_mail")} '
               f'<a href="/admin/mail">{s("accounts.mail_page.title")}</a></p>' if mail_warning else "")
    invite_email = _field("invite_email", tr("accounts.field.email"), "email", v.get("email", ""), e, "",
                          'maxlength="254" spellcheck="false" autocomplete="off"').replace('name="invite_email"', 'name="email"')
    invite_name = _field("invite_name", tr("accounts.admin.invite_name"), "text", v.get("name", ""), e, "",
                         'maxlength="40" autocomplete="off"', required=False).replace('name="invite_name"', 'name="name"')
    return layout(tr("accounts.admin.title"), f"""<h1>{s("accounts.admin.heading")}</h1>
{_admin_nav(admin)}
{warning}{_ok(note)}{_notice(e)}
<form method="get" action="/admin" class="row">
<label for="q">{s("accounts.admin.search_label")}</label>
<input id="q" name="q" type="text" value="{esc(q)}" maxlength="254" spellcheck="false">
<select name="only" aria-label="{s('accounts.admin.show_label')}">{_options(LIST_FILTERS, only, lambda k: s(f"accounts.admin.only.{k or 'all'}"))}</select>
<select name="sort" aria-label="{s('accounts.admin.sort_label')}">{_options(LIST_SORTS, sort, lambda k: s(f"accounts.admin.sort.{k}"))}</select>
<button class="quiet">{s("accounts.admin.show")}</button></form>
{table}
<p class="dim">{nav}</p>
<h2>{s("accounts.admin.invite_heading")}</h2>
<p class="dim">{s("accounts.admin.invite_lead")}</p>
<form method="post" action="/admin/invite"><input type="hidden" name="csrf" value="{esc(csrf)}">
{invite_email}
{invite_name}
<button>{s("accounts.admin.invite_submit")}</button></form>""", wide=True)


def admin_account(csrf: str, admin, user, sessions, apps, events, identities, codes_left: int,
                  note: str = "", errors: dict | None = None, role: str = "", admin_is_owner: bool = False) -> str:
    e = errors or {}
    uid = int(user["id"])
    own = uid == int(admin["id"])
    url = f"/admin/accounts/{uid}"
    reason = (f'<label for="reason">{s("accounts.admin.reason")}</label>'
              '<input id="reason" name="reason" type="text" maxlength="200">')
    if user["disabled_at"]:
        why = ": " + esc(user["disabled_reason"]) if user["disabled_reason"] else ""
        state = (f'<p class="notice">{s("accounts.admin.disabled_since", when=when(user["disabled_at"]))}{why}.</p>'
                 + _post(url + "/enable", csrf, tr("accounts.admin.enable"), quiet=False))
    else:
        state = (f'<p>{s("accounts.admin.active")}</p>'
                 f'<form method="post" action="{url}/disable"><input type="hidden" name="csrf" value="{esc(csrf)}">'
                 f'{reason}<button class="danger-button">{s("accounts.admin.disable")}</button></form>')
    stats = []
    for key, unit in (("ftp_w", " W"), ("country", ""), ("region", "")):
        if user[key]:
            stats.append(f"{s(f'accounts.admin.stat.{key}')} {esc(str(user[key]))}{unit}")
    linked = ", ".join(f'{esc(i["provider"].title())} ({esc(i["email"])})' for i in identities) or s("accounts.admin.none")
    devices = "".join(
        f'<li><b>{esc(browser(x["user_agent"]))}</b><br><span class="dim">{_session_line(x)}</span></li>' for x in sessions)
    connected = "".join(
        f'<li><b>{esc(a["label"] or a["app"])}</b><br><span class="dim">{_app_line(a)}</span>'
        + _post(url + "/apps", csrf, tr("accounts.apps.revoke"), f'<input type="hidden" name="id" value="{int(a["id"])}">') + "</li>"
        for a in apps)
    log = "".join(
        f'<li>{esc(event_text(x["kind"]))}{" (" + esc(x["detail"]) + ")" if x["detail"] else ""}'
        f'{" <b>" + s("accounts.admin.by", who=x["actor"]) + "</b>" if x["actor"] else ""}<br>'
        f'<span class="dim">{when(x["at"])}{" · " + esc(browser(x["user_agent"])) if x["user_agent"] else ""}'
        f'{" · " + esc(x["ip"]) if x["ip"] else ""}</span></li>' for x in events)
    if user["totp_enabled_at"]:
        two_step = (f'<p>{s("accounts.admin.two_step_on", since=when(user["totp_enabled_at"]), left=int(codes_left))}</p>'
                    f'<form method="post" action="{url}/two-step"><input type="hidden" name="csrf" value="{esc(csrf)}">'
                    + _field("confirm_email", tr("accounts.admin.two_step_confirm"), "email", "", e, "",
                             'autocomplete="off" maxlength="254" spellcheck="false"')
                    + f'<button class="danger-button">{s("accounts.admin.two_step_reset")}</button></form>')
    else:
        two_step = f'<p class="dim">{s("accounts.admin.off")}</p>'
    # the address
    confirm = ""
    if user["email_verified_at"]:
        email_state = s("accounts.admin.confirmed", when=when(user["email_verified_at"]))
    else:
        email_state = (s("accounts.admin.invited", when=when(user["invited_at"])) if user["invited_at"]
                       else s("accounts.admin.not_confirmed"))
        confirm = (_post(url + "/resend", csrf, tr("accounts.admin.resend"))
                   + f'<p class="hint">{s("accounts.admin.resend_hint")}</p>'
                   + _post(url + "/confirm-email", csrf, tr("accounts.admin.mark_confirmed")))
    change_email = "" if own else (
        f'<form method="post" action="{url}/email"><input type="hidden" name="csrf" value="{esc(csrf)}">'
        + _field("email", tr("accounts.admin.move_email"), "email", "", e, tr("accounts.admin.move_email_hint"),
                 'autocomplete="off" maxlength="254" spellcheck="false"')
        + f'<button class="quiet">{s("accounts.admin.move_email_submit")}</button></form>')
    # the administrator role
    if role == "owner":
        role_html = f'<p>{s("accounts.admin.role_owner")}</p>'
    elif role == "admin":
        by = " " + s("accounts.admin.role_given_by", who=user["admin_granted_by"]) if user["admin_granted_by"] else ""
        needs = "" if user["totp_enabled_at"] else " " + s("accounts.admin.role_needs_two_step")
        role_html = (f'<p>{s("accounts.admin.role_since", when=when(user["admin_granted_at"]))}{by}.{needs}</p>'
                     + ("" if own else _post(url + "/revoke-admin", csrf, tr("accounts.admin.revoke_role"))))
    else:
        role_html = f'<p class="dim">{s("accounts.admin.role_none")}</p>'
        if user["email_verified_at"] and not user["disabled_at"]:
            role_html += _post(url + "/grant-admin", csrf, tr("accounts.admin.grant_role"))
    delete = "" if own else (
        f'<h2>{s("accounts.admin.delete_heading")}</h2><p>{s("accounts.admin.delete_text")}</p>'
        f'<form method="post" action="{url}/delete"><input type="hidden" name="csrf" value="{esc(csrf)}">'
        + _field("delete_email", tr("accounts.admin.delete_confirm"), "email", "", e, "",
                 'autocomplete="off" maxlength="254" spellcheck="false"').replace('name="delete_email"', 'name="confirm_email"')
        + f'<button class="danger-button">{s("accounts.admin.delete")}</button></form>')
    password = s("accounts.admin.password_set") if user["password_hash"] else s("accounts.admin.password_none")
    if user["must_change_password"]:
        password += " · " + s("accounts.admin.must_change")
    last = when(user["last_login_at"]) if user["last_login_at"] else s("accounts.admin.never")
    return layout(f"acct-{uid}", f"""<h1>{esc(user["display_name"])} <span class="dim">acct-{uid}</span></h1>
{_admin_nav(admin)}
{_ok(note)}{_notice(e)}
<dl class="facts"><dt>{s("accounts.field.email")}</dt><dd>{esc(user["email"])} ({email_state})</dd>
<dt>{s("accounts.admin.col.created")}</dt><dd>{when(user["created_at"])}</dd>
<dt>{s("accounts.admin.col.last_login")}</dt><dd>{last}</dd>
<dt>{s("accounts.field.password")}</dt><dd>{password}</dd>
<dt>{s("accounts.admin.signs_in_with")}</dt><dd>{linked}</dd>
<dt>{s("accounts.admin.rider")}</dt><dd>{" · ".join(stats) or f'<span class="dim">{s("accounts.admin.no_numbers")}</span>'}</dd></dl>
<h2>{s("accounts.admin.account")}</h2>
{state}
<h2>{s("accounts.admin.email_heading")}</h2>
{confirm}{change_email}
<h2>{s("accounts.admin.role_heading")}</h2>
{role_html}
<h2>{s("accounts.security.two_step")}</h2>
{two_step}
<h2>{s("accounts.admin.devices", count=len(sessions))}</h2>
<ul class="list">{devices or f'<li class="dim">{s("accounts.admin.no_devices")}</li>'}</ul>
{_post(url + "/logout", csrf, tr("accounts.security.log_out_all")) if sessions else ""}
<h2>{s("accounts.admin.apps", count=len(apps))}</h2>
<ul class="list">{connected or f'<li class="dim">{s("accounts.apps.none")}</li>'}</ul>
{_post(url + "/apps", csrf, tr("accounts.admin.revoke_all"), '<input type="hidden" name="id" value="all">') if apps else ""}
<h2>{s("accounts.admin.log")}</h2>
<p class="dim">{s("accounts.admin.log_lead")}</p>
<ul class="list">{log or f'<li class="dim">{s("accounts.security.nothing_yet")}</li>'}</ul>
{delete}
<p class="foot"><a href="/admin">{s("accounts.admin.all_accounts")}</a></p>""", wide=True)


MAIL_FIELDS = ("host", "port", "tls", "user", "sender")
TLS_CHOICES = ("auto", "starttls", "ssl", "none")          # accounts.mail_page.tls.<key>


def admin_mail(csrf: str, admin, current: dict, env_vars: dict, can_change: bool, fixed: bool = False,
               local_test: bool = False, values: dict | None = None, errors: dict | None = None, note: str = "") -> str:
    """The mail server's settings. ``current``: name -> (value, source); the password's value
    never reaches the page, only whether there is one."""
    e = errors or {}
    v = {k: (values or {}).get(k, current[k][0]) for k in MAIL_FIELDS}

    def source(name: str) -> str:
        src = current[name][1]
        return tr("accounts.mail_page.now", source=tr(f"accounts.mail_page.source.{src}", var=env_vars[name]))
    has_password = bool(current["password"][0])
    ro = "" if can_change else " disabled"
    tls_options = "".join(f'<option value="{k}"{" selected" if k == str(v["tls"]) else ""}>{s(f"accounts.mail_page.tls.{k}")}</option>'
                          for k in TLS_CHOICES)
    fields = (
        _field("host", tr("accounts.mail_page.host"), "text", str(v["host"]), e, source("host"), f'maxlength="253" spellcheck="false"{ro}')
        + _field("port", tr("accounts.mail_page.port"), "number", str(v["port"]), e, source("port"), f'min="1" max="65535"{ro}')
        + f'<label for="tls">{s("accounts.mail_page.tls_label")}</label><select id="tls" name="tls"{ro}>{tls_options}</select>'
        + f'<p class="hint">{esc(source("tls"))}</p>'
        + (f'<p class="error">{esc(e["tls"])}</p>' if e.get("tls") else "")
        + _field("user", tr("accounts.mail_page.user"), "text", str(v["user"]), e,
                 source("user") + " " + tr("accounts.mail_page.user_hint"),
                 f'maxlength="254" spellcheck="false" autocomplete="off"{ro}', required=False)
        + _field("password", tr("accounts.field.password"), "password", "", e,
                 tr("accounts.mail_page.password_set" if has_password else "accounts.mail_page.password_unset")
                 + " " + source("password"), f'maxlength="512" autocomplete="new-password"{ro}', required=False)
        + ('<label class="check" for="clear_password"><input id="clear_password" name="clear_password" type="checkbox" '
           f'value="yes"{ro}><span>{s("accounts.mail_page.clear_password")}</span></label>' if has_password else "")
        + _field("sender", tr("accounts.mail_page.sender"), "text", str(v["sender"]), e,
                 source("sender") + " " + tr("accounts.mail_page.sender_hint"), f'maxlength="254" spellcheck="false"{ro}'))
    if can_change:
        form = (f'<form method="post" action="/admin/mail/save" novalidate><input type="hidden" name="csrf" value="{esc(csrf)}">'
                f'{fields}<button>{s("accounts.mail_page.save")}</button></form>')
    else:
        form = f'<p class="dim">{s("accounts.mail_page.owners_only")}</p><form>{fields}</form>'
    saved_any = any(src == "saved" for _v, src in current.values())
    reset = _post("/admin/mail/reset", csrf, tr("accounts.mail_page.reset")) if can_change and saved_any else ""
    test_error = f'<p class="notice" role="alert">{esc(e["test"])}</p>' if e.get("test") else ""
    return layout(tr("accounts.mail_page.title"), f"""<h1>{s("accounts.mail_page.title")}</h1>
{_admin_nav(admin)}
{f'<p class="notice" role="alert">{s("accounts.admin.local_mail")}</p>' if local_test else ''}
{f'<p class="notice">{s("accounts.mail_page.fixed")}</p>' if fixed else ''}
{_ok(note)}{_notice(e)}{test_error}
<p class="dim">{s("accounts.mail_page.lead")}</p>
{form}
{reset}
<h2>{s("accounts.mail_page.test_heading")}</h2>
<p>{s("accounts.mail_page.test_text", email=admin["email"])}</p>
{_post("/admin/mail/test", csrf, tr("accounts.mail_page.test_submit"))}""", wide=True)


def admin_denied(title: str, text: str) -> str:
    return layout(title, f"<h1>{esc(title)}</h1>\n<p>{esc(text)}</p>\n<p class=\"foot\"><a href=\"/account\">{s('accounts.account.back')}</a></p>")
