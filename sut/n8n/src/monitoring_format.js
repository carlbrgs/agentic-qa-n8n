// Agent monitoring, étape 2 : met la réponse de Prometheus au format du contrat commun
// { status, summary, evidence }.
const req = $('Construire la requête').first().json;
const res = $input.first().json;
const now = new Date().toISOString();

if (res.status !== 'success') {
  return [{ json: { status: 'unknown', summary: `Prometheus a répondu en erreur pour ${req.metric}.`, evidence: [] } }];
}

const values = (res.data?.result ?? []).map((r) => ({
  labels: r.metric,
  value: Math.round(Number(r.value[1]) * 100) / 100,
}));

let status = 'ok';
let summary;
if (values.length === 0) {
  status = req.unit === 'list' ? 'ok' : 'unknown';
  summary = req.unit === 'list' ? 'Aucune alerte active.'
    : `Données indisponibles : aucune série pour ${req.metric} sur ${req.service} (service inconnu ou non surveillé). Ne citer aucune valeur.`;
} else if (req.unit === 'list') {
  status = 'degraded';
  summary = `${values.length} alerte(s) active(s) : ` + values.map((v) => `${v.labels.alertname}${v.labels.job ? ' sur ' + v.labels.job : ''}`).join(', ') + '.';
} else if (req.unit === 'bool') {
  const up = values[0].value === 1;
  status = up ? 'ok' : 'down';
  summary = up ? `${req.service} répond aux sondes.` : `${req.service} ne répond plus aux sondes (up = 0).`;
} else {
  const v = values[0].value;
  if (req.metric === 'service_availability_24h') status = v < 99 ? 'degraded' : 'ok';
  else if (req.metric === 'service_error_rate') status = v > 5 ? 'degraded' : 'ok';
  else status = v > 90 ? 'degraded' : 'ok';
  summary = `${req.description} : ${v} ${req.unit}.`;
}

return [{ json: {
  status,
  summary,
  evidence: [{ source: 'prometheus', metric: req.metric, query: req.query, unit: req.unit, values, at: now }],
} }];
