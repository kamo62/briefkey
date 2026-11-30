const element = (id) => document.getElementById(id);
const role = { owner: false };
let token = '';
let busy = false;
let lastEvent = null;
let eventFilters = new URLSearchParams();
let selectedHistory = null;
let promotion = null;
let batchReady = false;
let applications = [];
let accountsAfter = null;

function message(text) {
  element('status').textContent = text;
}

function handle(id, action, clearStatus = true) {
  const node = element(id);
  node.addEventListener(node.tagName === 'FORM' ? 'submit' :
    node.tagName === 'SELECT' ? 'change' : 'click', run(action, clearStatus));
}

function run(action, clearStatus = true) {
  return async (event) => {
    event.preventDefault();
    if (busy) return;
    busy = true;
    if (clearStatus) message('');
    try {
      await action(event);
    } catch (error) {
      message(error.message);
    } finally {
      busy = false;
    }
  };
}

async function api(path, method = 'GET', data) {
  const headers = { Authorization: 'Bearer ' + token };
  if (data !== undefined) headers['Content-Type'] = 'application/json';
  const response = await fetch(path, {
    method, headers, cache: 'no-store',
    body: data === undefined ? undefined : JSON.stringify(data),
  });
  if (response.status === 204) return;
  const body = await response.json().catch(() => null);
  if (!response.ok) {
    throw new Error(typeof body?.detail === 'string' ? body.detail : 'Request failed (' + response.status + ')');
  }
  return body;
}

function options(id, rows, value, label, selected) {
  const select = element(id);
  select.replaceChildren(...rows.map(row => new Option(row[label], row[value])));
  if (rows.some(row => row[value] === selected)) select.value = selected;
}

function scope() {
  return '/workspace/projects/' + element('project').value +
    '/environments/' + element('environment').value;
}

function button(text, action) {
  const control = document.createElement('button');
  control.type = 'button';
  control.textContent = text;
  control.onclick = run(action);
  return control;
}

function item(text, ...actions) {
  const row = document.createElement('li');
  row.textContent = text;
  row.append(...actions);
  return row;
}

function showList(id, rows, empty) {
  element(id).replaceChildren(...(rows.length ? rows : [item(empty)]));
}

function clearReveal() {
  element('value').value = '';
  element('reveal-value').hidden = true;
}

async function refreshProjects(selected = element('project').value, environment) {
  const projects = await api('/workspace/projects');
  options('project', projects, 'slug', 'name', selected);
  if (!projects.length && !role.owner) message('No project access. Ask your project owner.');
  await refreshEnvironments(environment);
}

async function refreshEnvironments(selected = element('environment').value) {
  const project = element('project').value;
  element('create-environment').hidden = !project;
  const rows = project ? await api('/workspace/projects/' + project + '/environments') : [];
  options('environment', rows, 'slug', 'slug', selected);
  await refreshScope();
}

async function refreshScope() {
  clearReveal();
  clearSession();
  clearInvite();
  clearPromotion();
  clearBatch();
  element('app-access-panel').hidden = true;
  selectedHistory = null;
  element('version-history').hidden = true;
  const active = Boolean(element('project').value && element('environment').value);
  element('environment-view').hidden = !active;
  element('membership').hidden = !active;
  if (!active) return;

  const path = scope();
  const [credentials, registrations] = await Promise.all([
    api(path + '/credentials'), api(path + '/applications')
  ]);
  applications = registrations;
  await renderApplications(path, credentials);
  showList('credentials', credentials.map(credential => {
    const reveal = button('Reveal value', async () => {
      clearReveal();
      const result = await api(path + '/credentials/' + credential.alias + '/reveal', 'POST');
      element('value').value = result.value;
      element('reveal-value').hidden = false;
      message('Credential revealed.');
      if (role.owner) await refreshEvents(path);
    });
    const label = credential.alias + ' · v' + credential.version +
      (credential.description ? ' · ' + credential.description : '') +
      (credential.retired_at ? ' · retired' : '');
    if (!role.owner) return item(label, reveal);
    const rotate = button('Rotate', () => {
      element('alias').value = credential.alias;
      element('description').value = credential.description;
      element('expected-version').value = credential.version;
      element('secret').focus();
    });
    const history = button('Version history', () => showHistory(path, credential));
    const state = button(credential.retired_at ? 'Reactivate' : 'Retire', async () => {
      if (!credential.retired_at && !window.confirm('Retire this credential for future use?')) return;
      await api(path + '/credentials/' + credential.alias + '/state', 'PUT', {
        retired: !credential.retired_at,
      });
      await refreshScope();
    });
    if (credential.retired_at) return item(label, history, state);
    const actions = [reveal, rotate, history, state];
    if (element('environment').options.length > 1) {
      actions.push(button('Promote', () => openPromotion(path, credential)));
    }
    return item(label, ...actions);
  }), 'No credentials in this environment.');

  if (role.owner) await refreshOwner(path);
}

async function showHistory(path, credential, before = null) {
  const base = path + '/credentials/' + credential.alias;
  const versions = await api(base + '/versions' + (before === null ? '' : '?before=' + before));
  element('version-heading').textContent = 'Version history · ' + credential.alias;
  const rows = versions.map(version => {
    const label = 'v' + version.version + (version.restored_from ?
      ' · restored from v' + version.restored_from : '') +
      (version.promoted_from ?
        ' · promoted from ' + version.promoted_from.environment + '/' + version.promoted_from.alias +
          ' v' + version.promoted_from.version : '');
    if (credential.retired_at || version.version === credential.version) return item(label);
    return item(label, button('Restore v' + version.version, async () => {
      if (!window.confirm('Restore v' + version.version + ' as a new version?')) return;
      const result = await api(base + '/restore', 'POST', {
        source_version: version.version, expected_version: credential.version,
      });
      await refreshScope();
      message('Restored as v' + result.version + '.');
    }));
  });
  if (before === null) showList('versions', rows, 'No credential versions.');
  else element('versions').append(...rows);
  selectedHistory = { path, credential, before: versions.at(-1)?.version };
  element('version-history').hidden = false;
  element('older-versions').hidden = versions.length < 50;
}

async function renderApplications(path, credentials) {
  const choices = applications.filter(application => application.available);
  options('selected-app', choices, 'slug', 'name', element('selected-app').value);
  const aliases = credentials.filter(credential => credential.retired_at === null);
  options('app-alias', aliases, 'alias', 'alias', element('app-alias').value);
  element('register-app-submit').disabled = aliases.length === 0;
  element('register-application').hidden = !role.owner;
  showList('registered-apps', applications.map(application => {
    const label = application.name + ' · ' + application.adapter + ' · ' + application.alias +
      (application.available ? '' : ' · unavailable');
    if (!role.owner || application.slug === 'payments') return item(label);
    const disabled = application.disabled_at !== null;
    const change = button(disabled ? 'Enable ' + application.name : 'Disable ' + application.name, async () => {
      await api(path + '/applications/' + application.slug + '/state', 'PUT', { disabled: !disabled });
      await refreshScope();
      message(disabled ? 'Application enabled.' : 'Application disabled.');
    });
    if (!application.restricted) return item(label, change);
    const access = button('Manage access to ' + application.name, () => refreshApplicationAccess(path, application));
    return item(label + ' · restricted', change, access);
  }), 'No applications available.');
  await refreshApplicationSessions(path);
}

async function refreshApplicationAccess(path, application) {
  const access = path + '/applications/' + application.slug + '/access';
  const developers = await api(access);
  element('app-access-heading').textContent = 'Access to ' + application.name;
  showList('app-access-members', developers.map(developer => {
    const action = button((developer.allowed ? 'Remove access for ' : 'Grant access to ') + developer.display_name,
      async () => {
        await api(access + '/' + developer.actor, 'PUT', { enabled: !developer.allowed });
        await refreshApplicationAccess(path, application);
        await refreshApplicationSessions(path);
        await refreshEvents(path);
        message(developer.allowed ? 'Application access removed.' : 'Application access granted.');
      });
    return item(developer.display_name + (developer.allowed ? ' · allowed' : ' · no access'), action);
  }), 'Assign a developer to this environment first.');
  element('app-access-panel').hidden = false;
}

handle('hide-app-access', () => {
  element('app-access-panel').hidden = true;
});
function applicationPath(path) {
  const application = element('selected-app').value;
  return application ? path + '/applications/' + application : null;
}

async function refreshApplicationSessions(path) {
  const selected = applicationPath(path);
  element('issue-session').disabled = selected === null;
  const sessions = selected ? await api(selected + '/sessions') : [];
  showSessions(selected, sessions);
}

function clearSession() {
  element('session-token').value = '';
  element('issued-session').hidden = true;
}

function showSessions(application, sessions) {
  showList('sessions', sessions.map(session => item(
    session.actor + ' · Expires ' + new Date(session.expires_at * 1000).toLocaleTimeString(),
    button('Revoke session', async () => {
      await api(application + '/sessions/' + session.id, 'DELETE');
      await refreshScope();
      message('Application session revoked.');
    })
  )), 'No active application sessions.');
}

async function refreshOwner(path) {
  const [members, requests] = await Promise.all([api(path + '/members'), api(path + '/requests')]);
  await Promise.all([refreshInvites(path), refreshAccounts(path)]);
  showList('members', members.map(member => item(
    member.display_name + (member.can_reveal ? ' · reveal allowed' : ''),
    button('Remove ' + member.display_name, async () => {
      await api(path + '/members/' + member.actor, 'DELETE');
      message('Membership removed.');
      await refreshScope();
    })
  )), 'No members assigned.');
  showList('requests', requests.map(request => {
    const requestPath = path + '/requests/' + request.id;
    const actions = [];
    if (request.state === 'pending') {
      for (const state of ['approved', 'denied']) {
        actions.push(button(state === 'approved' ? 'Approve catalogue check' : 'Deny catalogue check', async () => {
          await api(requestPath, 'PUT', { state });
          await refreshScope();
        }));
      }
    }
    if (request.state === 'executing') {
      actions.push(button('Mark outcome unknown', async () => {
        if (!window.confirm('Record the outcome as unknown? Briefkey will never rerun this approval.')) return;
        await api(requestPath + '/reconcile', 'POST');
        await refreshScope();
      }));
    }
    const state = request.state === 'outcome_unknown' ? 'outcome unknown' : request.state;
    return item('Catalogue check · ' + state + ' · ' + (request.item || 'legacy request') + ' · ' + request.id, ...actions);
  }), 'No agent requests.');
  await refreshEvents(path);
}

async function refreshEvents(path, before = null) {
  const query = new URLSearchParams(eventFilters);
  if (before !== null) query.set('before', before);
  const rows = await api(path + '/activity?' + query);
  const items = rows.map(row => item([
    new Date(row.occurred_at * 1000).toLocaleString(), row.actor, row.action,
    row.subject, row.version && 'v' + row.version, row.request_id
  ].filter(Boolean).join(' · ')));
  if (before === null) showList('events', items, 'No activity.');
  else element('events').append(...items);
  lastEvent = rows.at(-1)?.id ?? null;
  element('older').hidden = rows.length < 50;
}

async function openWorkspace(project, environment) {
  const account = await api('/workspace/identity');
  if (account.actor === 'agent') {
    token = '';
    throw new Error('Use the agent account with the MCP adapter.');
  }
  role.owner = account.actor === 'owner';
  for (const id of ['management', 'store-credential', 'request-panel', 'activity-panel', 'batch-panel']) {
    element(id).hidden = !role.owner;
  }
  element('sign-out').hidden = false;
  element('sign-in').hidden = true;
  element('workspace').hidden = false;
  await refreshProjects(project, environment);
}

function clearInvite() {
  element('issued-invite-token').value = '';
  element('issued-invite').hidden = true;
}

async function refreshInvites(path) {
  const invites = await api(path + '/invites');
  showList('invites', invites.map(invite => item(
    invite.display_name + ' · Expires ' + new Date(invite.expires_at * 1000).toLocaleTimeString(),
    button('Revoke invitation', async () => {
      await api(path + '/invites/' + invite.id, 'DELETE');
      clearInvite();
      await refreshInvites(path);
    })
  )), 'No pending invitations.');
}

async function refreshAccounts(path, after = null) {
  const entries = await api('/workspace/accounts' + (after === null ? '' : '?after=' + after));
  const rows = entries.map(account => {
    if (account.disabled_at !== null) return item(account.display_name + ' · disabled');
    const assign = button('Assign ' + account.display_name, async () => {
      await api(path + '/members/' + account.id, 'PUT', { can_reveal: false });
      await refreshScope();
      message('Developer assigned without reveal permission.');
    });
    const disable = button('Disable ' + account.display_name, async () => {
      if (!window.confirm('Disable this developer account and revoke access to all environments?')) return;
      await api('/workspace/accounts/' + account.id, 'DELETE');
      await refreshScope();
      message('Developer account disabled.');
    });
    return item(account.display_name, assign, disable);
  });
  if (after === null) showList('account-directory', rows, 'No local developer accounts.');
  else element('account-directory').append(...rows);
  accountsAfter = entries.at(-1)?.id ?? null;
  element('more-accounts').hidden = entries.length < 50;
}

handle('more-accounts', () => refreshAccounts(scope(), accountsAfter));
handle('login', async () => {
  token = element('token').value.trim();
  element('token').value = '';
  await openWorkspace();
});
handle('accept-invite', async () => {
  const invitation = element('invite-token').value.trim();
  element('invite-token').value = '';
  const accepted = await api('/workspace/invite-acceptance', 'POST', { token: invitation });
  token = accepted.token;
  await openWorkspace(accepted.project, accepted.environment);
  element('issued-account-token').value = token;
  element('accepted-account').hidden = false;
  message('Invitation accepted.');
});
handle('hide-account-token', () => {
  element('issued-account-token').value = '';
  element('accepted-account').hidden = true;
});
handle('hide-invite', clearInvite);
handle('new-invite', async ({ target }) => {
  const path = scope();
  clearInvite();
  const invite = await api(path + '/invites', 'POST', {
    display_name: element('invite-name').value, can_reveal: element('invite-reveal').checked,
  });
  target.reset();
  element('issued-invite-token').value = invite.token;
  element('issued-invite').hidden = false;
  await refreshInvites(path);
  await refreshEvents(path);
  message('Invitation issued.');
});
handle('sign-out', () => location.reload());
handle('project', () => refreshEnvironments());
handle('environment', refreshScope);
handle('refresh', () => refreshProjects());
handle('hide-value', clearReveal);
handle('hide-session', clearSession);
handle('selected-app', async () => {
  clearSession();
  await refreshApplicationSessions(scope());
});
handle('register-application', async ({ target }) => {
  await api(scope() + '/applications', 'POST', {
    slug: element('app-slug').value,
    name: element('app-name').value,
    adapter: element('app-adapter').value,
    alias: element('app-alias').value, restricted: element('app-restricted').checked,
  });
  target.reset();
  await refreshScope();
  message('Application registered.');
});
handle('issue-session', async () => {
  const path = scope();
  const application = applicationPath(path);
  if (!application) return;
  clearSession();
  const session = await api(application + '/sessions', 'POST');
  element('payments-url').value = location.origin + application;
  element('session-token').value = session.token;
  element('session-expiry').textContent = 'Expires ' + new Date(session.expires_at * 1000).toLocaleString();
  element('issued-session').hidden = false;
  await refreshApplicationSessions(path);
  if (role.owner) await refreshEvents(path);
  message('Application session issued.');
});
handle('activity-filter', async () => {
  eventFilters = new URLSearchParams();
  for (const [field, id] of [
    ['actor', 'event-actor'], ['action', 'event-action'], ['request_id', 'event-request'],
  ]) {
    const value = element(id).value.trim();
    if (value) eventFilters.set(field, value);
  }
  await refreshEvents(scope());
});
handle('clear-activity-filter', async () => {
  element('activity-filter').reset();
  eventFilters = new URLSearchParams();
  await refreshEvents(scope());
});
handle('export-events', async () => {
  const response = await fetch(scope() + '/activity/export?' + eventFilters, {
    headers: { Authorization: 'Bearer ' + token }, cache: 'no-store',
  });
  if (!response.ok) {
    const error = await response.json().catch(() => null);
    throw new Error(error?.detail || 'Activity download failed.');
  }
  const download = document.createElement('a');
  const url = URL.createObjectURL(await response.blob());
  download.href = url;
  download.download = 'briefkey-' + element('project').value + '-' + element('environment').value + '-activity.ndjson';
  download.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
});
handle('older', () => refreshEvents(scope(), lastEvent));
function clearPromotion() {
  promotion = null;
  element('promote-credential').hidden = true;
}

function openPromotion(path, credential) {
  promotion = { path, credential };
  const source = element('environment').value;
  const destinations = Array.from(element('environment').options)
    .filter(option => option.value !== source)
    .map(option => ({ slug: option.value, name: option.text }));
  options('promotion-environment', destinations, 'slug', 'name');
  element('promotion-heading').textContent = 'Promote ' + credential.alias + ' v' + credential.version;
  element('promotion-alias').value = credential.alias;
  element('promotion-version').value = '0';
  element('promote-credential').hidden = false;
  element('promotion-environment').focus();
}

handle('cancel-promotion', clearPromotion);
handle('promote-credential', async () => {
  const { path, credential } = promotion;
  const result = await api(path + '/credentials/' + credential.alias + '/promote', 'POST', {
    source_version: credential.version,
    destination: {
      environment: element('promotion-environment').value,
      alias: element('promotion-alias').value,
      expected_version: Number(element('promotion-version').value),
    },
  });
  clearPromotion();
  await refreshEvents(path);
  message('Promoted to ' + result.environment + '/' + result.alias + ' v' + result.version + '.');
});
handle('older-versions', () => {
  if (selectedHistory?.before) {
    return showHistory(selectedHistory.path, selectedHistory.credential, selectedHistory.before);
  }
});
handle('create-project', async ({ target }) => {
  const slug = element('project-slug').value;
  await api('/workspace/projects', 'POST', { slug, name: element('project-name').value });
  target.reset();
  await refreshProjects(slug);
  message('Project created.');
});
handle('create-environment', async ({ target }) => {
  const slug = element('environment-slug').value;
  await api('/workspace/projects/' + element('project').value + '/environments/' + slug, 'PUT');
  target.reset();
  await refreshEnvironments(slug);
  message('Environment created.');
});
handle('set-member', async () => {
  await api(scope() + '/members/' + element('member').value, 'PUT', {
    can_reveal: element('can-reveal').checked,
  });
  await refreshScope();
  message('Membership saved.');
});
handle('store-credential', async ({ target }) => {
  const value = element('secret').value;
  element('secret').value = '';
  await api(scope() + '/credentials/' + element('alias').value, 'PUT', {
    value, expected_version: Number(element('expected-version').value),
    description: element('description').value,
  });
  target.reset();
  await refreshScope();
  message('Credential version stored.');
});


function resetBatchPreview() {
  batchReady = false;
  element('apply-batch').disabled = true;
  element('batch-preview').replaceChildren();
}

function clearBatch() {
  element('credential-entries').value = '';
  resetBatchPreview();
}

function readBatch() {
  try {
    const entries = JSON.parse(element('credential-entries').value);
    if (Array.isArray(entries)) return { entries };
  } catch {
    // The parse error can include the secret value.
  }
  throw new Error('Enter a valid JSON array of credential entries.');
}

element('credential-entries').addEventListener('input', resetBatchPreview);
handle('clear-batch', clearBatch);
handle('credential-batch', async () => {
  resetBatchPreview();
  const input = element('credential-entries');
  const submitted = input.value;
  const { changes } = await api(scope() + '/credential-batches/preview', 'POST', readBatch());
  if (input.value !== submitted) return;
  showList('batch-preview', changes.map(({ alias, current_version, next_version }) =>
    item(alias + ' · ' + (current_version ? 'v' + current_version : 'new') + ' → v' + next_version)
  ), 'No changes.');
  batchReady = true;
  element('apply-batch').disabled = false;
});
handle('apply-batch', async () => {
  if (!batchReady) return;
  const body = readBatch();
  resetBatchPreview();
  const result = await api(scope() + '/credential-batches', 'POST', body);
  clearBatch();
  await refreshScope();
  message('Stored ' + result.changes.length + ' credential versions.');
});
