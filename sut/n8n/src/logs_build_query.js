// Agent logs, étape 1 : construit la requête LogQL à partir d'entrées validées.
const input = $input.first().json;
const service = String(input.service ?? 'demo-app').trim() || 'demo-app';
const minutes = Math.min(1440, Math.max(1, Number(input.minutes) || 30));
const onlyErrors = String(input.filter ?? 'errors') !== 'all';

if (!/^[a-z0-9][a-z0-9_.-]{0,62}$/.test(service)) {
  return [{ json: { valid: false, error: `Nom de service invalide : "${service}"` } }];
}

const selector = `{container="${service}"}`;
const query = onlyErrors ? `${selector} |~ "(?i)(error|warn|exception|fatal|critical)"` : selector;
const endNs = BigInt(Date.now()) * 1000000n;
const startNs = endNs - BigInt(minutes) * 60n * 1000000000n;

return [{ json: { valid: true, service, minutes, onlyErrors, query, start: startNs.toString(), end: endNs.toString(), limit: 200 } }];
