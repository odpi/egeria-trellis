/** Which login a run on a database uses, when it is not the shared one: a saved login (one's own, or one somebody shared), or another
 *  one typed here, for this run only or to keep under a name. The two dialogs that offer another login draw this and ask `read()`.
 *
 *  A saved login is only its id here: the server holds the password and never sends it. One typed here is in its input and in the one
 *  request that uses or saves it, never an attribute or a URL. Nothing is chosen for the person when there is a choice to make. */
import { esc } from '/static/next/app.js';
import { listLogins, removeLogin, saveLogin, shareLogin } from '/static/re-api.js';
import { rememberedCredential, setRemembered } from '/static/next/run-credential.js';

const link = (attr, words) => `<button type="button" ${attr} class="cursor-pointer bg-transparent p-0 text-ink underline">${words}</button>`;
/** The label stays on view: the user the database knows and the name to save under are easy to mix up once both are typed. */
const field = (attr, type, label, example = '') => `<label class="flex min-w-0 max-w-full flex-col text-ink-muted"><span>${label}</span>
  <input ${attr} type="${type}" autocomplete="off" placeholder="${example}"
    class="min-w-0 max-w-full rounded-sm border border-rule bg-transparent px-2 py-[3px] text-caveat text-ink"></label>`;

const SEEN_BY_ALL = 'Everyone who can see this database will see the results of this run, labelled with the login used.';
const SHARING_MEANS = 'Let anyone who can run a survey on this database use this login? They will not see the password.';
const REMOVING_MEANS = 'Remove this login? A run waiting to start with it will stop. Results already made keep its name.';

/** "ran as <user> (login Payroll, saved by ann)", or the scope for a login typed for one run. From what the run recorded. */
export function ranAsHtml(a) {
  if (!a || !a.user) return '';
  const which = a.login ? `login ${a.login}${a.login_owner ? `, saved by ${a.login_owner}` : ''}` : a.scope || 'this run';
  return `ran as <span class="font-mono">${esc(a.user)}</span> (${esc(which)})`;
}

/** The same, short, beside a result: "login Payroll", or the user of a login typed for one run. Who saved it is on hover. */
export function madeWithHtml(a) {
  return a.login ? `<span title="${esc(`connected as ${a.user}${a.login_owner ? `; login saved by ${a.login_owner}` : ''}`)}">login ${esc(a.login)}</span>`
    : `login <span class="font-mono">${esc(a.user)}</span>`;
}

function loginRow(login) {
  const whose = login.mine ? (login.shared ? 'yours, shared' : 'yours, private') : `shared by ${login.owner}`;
  const off = login.address_changed;
  return `<div data-login-row="${esc(login.id)}" class="mt-s1">
    <div class="flex flex-wrap items-baseline gap-x-s2">
      <label class="flex min-w-0 items-baseline gap-s2 text-ink">
        <input type="radio" name="login-choice" value="${esc(login.id)}" ${off ? 'disabled' : ''}>
        <span class="min-w-0 break-words">${esc(login.name)} · <span class="font-mono">${esc(login.user)}</span>
          <span class="text-ink-muted">· ${esc(whose)}</span></span>
      </label>
      ${login.mine ? `<span data-login-acts class="flex gap-x-s2">${link('data-login-share', login.shared ? 'stop sharing' : 'share…')}
      ${link('data-login-remove', 'remove…')}</span>` : ''}
    </div>
    ${login.purpose ? `<div class="ml-s5 text-ink-muted">${esc(login.purpose)}</div>` : ''}
    ${off ? `<div class="ml-s5 text-state-warn">The database's address has changed since this login was saved. ${login.mine
      ? 'Remove it and save it again to use it.' : `${esc(login.owner)} needs to save it again.`}</div>` : ''}
    <div data-login-ask class="ml-s5"></div>
  </div>`;
}

function anotherHtml() {
  return `<div data-login-another-fields class="hidden">
    <div class="mt-s1 flex flex-wrap items-center gap-s2">
      ${field('data-run-override-user', 'text', 'database user')}
      ${field('data-run-override-password', 'password', 'password')}
    </div>
    <label class="mt-s1 flex items-baseline gap-s2 text-ink">
      <input type="radio" name="login-keep" value="once" checked><span>For this run only</span></label>
    <div data-login-once class="ml-s5 text-ink-muted">
      <label class="flex items-baseline gap-s2"><input type="checkbox" data-run-override-remember>
        <span>remember for this session</span></label>
      <div>It is not saved. If remembered, it is forgotten when this tab reloads.</div>
    </div>
    <label class="mt-s1 flex items-baseline gap-s2 text-ink">
      <input type="radio" name="login-keep" value="save"><span>Save it as a login of mine, then run</span></label>
    <div data-login-cannot-save class="ml-s5 text-ink-muted"></div>
    <div data-login-save class="ml-s5 hidden text-ink-muted">
      <div class="flex flex-wrap items-center gap-s2">
        ${field('data-login-name maxlength="60"', 'text', 'name to save it under', 'such as Payroll')}
        ${field('data-login-purpose maxlength="200"', 'text', 'what it is for (optional)')}
      </div>
      <div>Only you can use it until you share it. Its name and its user are shown beside the results it makes, never the
        password. It is tested first, and not saved if the database refuses it.</div>
    </div>
  </div>`;
}

/** Draw the choice in `host`. Returns `{ typed(), read() }`: `typed()` is the user and password typed here, or null after saying what is
 *  missing; `read()` resolves to `{ credential }` for the run (`{login_id}` or `{user, password}`), or to `{ error: true }`
 *  after saying why. It saves the login first when that was chosen. */
export function mountLoginChoice(host, slug) {
  host.innerHTML = `<div data-login-choice class="max-w-[70ch] text-caveat">
    <div data-login-list></div>
    <label data-login-another class="mt-s1 hidden items-baseline gap-s2 text-ink">
      <input type="radio" name="login-choice" value="another"><span>Another login</span></label>
    ${anotherHtml()}
    <div data-login-notice class="mt-s1 text-ink-muted"></div>
    <div data-run-override-error role="alert" class="text-state-warn"></div>
  </div>`;
  const root = host.firstElementChild;                  // kept, so an answer that arrives after the dialog closed changes nothing else
  const q = (s) => root.querySelector(s);
  const error = q('[data-run-override-error]');
  const user = q('[data-run-override-user]');
  const password = q('[data-run-override-password]');
  const another = q('input[value="another"]');
  let logins = [];

  const chosen = () => root.querySelector('input[name="login-choice"]:checked')?.value || '';
  const keeping = () => root.querySelector('input[name="login-keep"]:checked').value === 'save';
  const draw = () => {
    const isAnother = chosen() === 'another';
    q('[data-login-another-fields]').classList.toggle('hidden', !isAnother);
    q('[data-login-once]').classList.toggle('hidden', keeping());
    q('[data-login-save]').classList.toggle('hidden', !keeping());
    const saved = logins.find((l) => l.id === chosen());
    q('[data-login-notice]').textContent = isAnother || (saved && !saved.shared) ? SEEN_BY_ALL : '';
  };
  root.addEventListener('change', () => { error.textContent = ''; draw(); });

  // Values go in as PROPERTIES: a password is never an attribute or markup.
  const mem = rememberedCredential(slug);
  if (mem) {
    user.value = mem.user;
    password.value = mem.password;
    q('[data-run-override-remember]').checked = true;
  }
  another.checked = true;
  draw();

  const show = (keepChoice) => {
    const was = keepChoice ? chosen() : '';
    q('[data-login-list]').innerHTML = logins.map(loginRow).join('');
    q('[data-login-another]').classList.toggle('hidden', !logins.length);
    q('[data-login-another]').classList.toggle('flex', !!logins.length);
    const again = [...root.querySelectorAll('input[name="login-choice"]')].find((r) => r.value === was && !r.disabled);
    if (again) again.checked = true;
    if (!logins.length) another.checked = true;
    root.querySelectorAll('[data-login-row]').forEach((row) => bindRow(row, logins.find((l) => l.id === row.dataset.loginRow)));
    draw();
  };
  const load = async () => {
    try {
      const res = await listLogins(slug);
      logins = (res && res.logins) || [];
      const cannot = (res && res.cannot_save) || '';
      q('[data-login-cannot-save]').textContent = cannot;
      q('input[value="save"]').disabled = !!cannot;
      if (cannot) q('input[value="once"]').checked = true;
      const busy = mem || user.value || password.value;                  // they already started on another login
      if (logins.length && !busy) another.checked = false;
      show(!!busy);
    } catch (err) {
      q('[data-login-list]').innerHTML = `<div data-login-unread class="text-state-warn">Saved logins could not be read: ${esc(err.message || 'no answer')}</div>`;
    }
  };

  /** Sharing and removing ask first, in place of the two links; to stop sharing does not. */
  function bindRow(row, login) {
    const ask = row.querySelector('[data-login-ask]');
    const act = async (b, change) => {
      if (b.disabled) return;
      b.disabled = true;
      try { await change(); } catch (err) {
        ask.innerHTML = `<div class="text-state-warn" role="alert">${esc(err.message || 'Not changed.')}</div>`;
        b.disabled = false;
        return;
      }
      show(true);
      const now = [...root.querySelectorAll('[data-login-row]')].find((r) => r.dataset.loginRow === login.id);
      (now?.querySelector('[data-login-share]') || root.querySelector('input[name="login-choice"]')).focus();     // the pressed button is gone
    };
    const replace = async (shared) => {
      const now = await shareLogin(slug, login.id, shared);
      logins = logins.map((l) => (l.id === login.id ? { ...l, ...now } : l));
    };
    const acts = row.querySelector('[data-login-acts]');
    const askFirst = (pressed, words, yes, no, change) => {
      acts.classList.replace('flex', 'hidden');
      ask.innerHTML = `<div data-login-question role="group" tabindex="-1" aria-label="${esc(words)}" class="text-ink-muted">${esc(words)}
        ${link(`data-login-yes aria-label="${esc(yes)}"`, 'Yes')}
        ${link(`data-login-no aria-label="${esc(no)}"`, 'No')}</div>`;
      ask.querySelector('[data-login-yes]').addEventListener('click', (e) => act(e.currentTarget, change));
      ask.querySelector('[data-login-no]').addEventListener('click', () => {
        ask.innerHTML = '';
        acts.classList.replace('hidden', 'flex');
        pressed.focus();
      });
      ask.querySelector('[data-login-question]').focus();          // the question, not "Yes": a second Enter must not answer it
    };
    row.querySelector('[data-login-share]')?.addEventListener('click', (e) => (login.shared
      ? act(e.currentTarget, () => replace(false))
      : askFirst(e.currentTarget, SHARING_MEANS, `Yes, share ${login.name}`, `No, do not share ${login.name}`, () => replace(true))));
    row.querySelector('[data-login-remove]')?.addEventListener('click', (e) => askFirst(e.currentTarget, REMOVING_MEANS, `Yes, remove ${login.name}`, `No, keep ${login.name}`, async () => {
      await removeLogin(slug, login.id);
      logins = logins.filter((l) => l.id !== login.id);
    }));
  }

  const typed = () => {
    const u = user.value.trim();
    if (chosen() === 'another' && u && password.value) return { user: u, password: password.value };
    error.textContent = chosen() === 'another' ? 'Type both a database user and a password.'
      : 'Type the login to use under "Another login".';
    return null;
  };

  load();
  return {
    typed,
    async read() {
      error.textContent = '';
      const which = chosen();
      if (!which) { error.textContent = 'Choose a login.'; return { error: true }; }
      if (which !== 'another') return { credential: { login_id: which } };
      const credential = typed();
      if (!credential) return { error: true };
      if (!keeping()) {
        setRemembered(slug, credential, q('[data-run-override-remember]').checked);
        return { credential };
      }
      let saved;
      try {
        saved = await saveLogin(slug, { ...credential, name: q('[data-login-name]').value.trim(), purpose: q('[data-login-purpose]').value.trim() });
      } catch (err) {
        error.textContent = err.status === 401 ? 'Not saved: sign in to save a login.' : (err.message || 'Not saved.');
        return { error: true };
      }
      password.value = '';
      setRemembered(slug, null, false);
      return { credential: { login_id: saved.id } };
    },
  };
}
