// Agent monitoring, étape 1 : transforme une clé du catalogue en requête PromQL.
// Le LLM ne peut choisir qu'une clé de cette liste : il n'écrit jamais de PromQL.
// Ce catalogue doit rester identique à sut/prometheus/queries.yml (vérifié par les tests).
const CATALOG = {
  cpu_percent: { query: '100 - avg(rate(node_cpu_seconds_total{mode="idle"}[5m])) * 100', unit: '%', description: 'Utilisation CPU du VPS' },
  memory_percent: { query: '(1 - node_memory_MemAvailable_bytes / node_memory_MemTotal_bytes) * 100', unit: '%', description: 'Utilisation RAM du VPS' },
  disk_percent: { query: '(1 - node_filesystem_avail_bytes{mountpoint="/"} / node_filesystem_size_bytes{mountpoint="/"}) * 100', unit: '%', description: 'Utilisation du disque /' },
  service_up: { query: 'up{job="{service}"}', unit: 'bool', description: '1 si le service répond, 0 sinon' },
  service_availability_24h: { query: 'avg_over_time(up{job="{service}"}[24h]) * 100', unit: '%', description: 'Disponibilité du service sur 24 h' },
  service_error_rate: { query: 'sum(rate(demo_http_requests_total{job="{service}",status=~"5.."}[5m])) / clamp_min(sum(rate(demo_http_requests_total{job="{service}"}[5m])), 1e-9) * 100', unit: '%', description: 'Part des réponses 5xx sur 5 min' },
  active_alerts: { query: 'ALERTS{alertstate="firing"}', unit: 'list', description: 'Alertes actives' },
};

const input = $input.first().json;
const metric = String(input.metric ?? '').trim();
const service = String(input.service ?? 'demo-app').trim() || 'demo-app';

if (!Object.hasOwn(CATALOG, metric)) {
  return [{ json: { valid: false, error: `Métrique inconnue : "${metric}". Clés autorisées : ${Object.keys(CATALOG).join(', ')}` } }];
}
if (!/^[a-z0-9][a-z0-9_-]{0,62}$/.test(service)) {
  return [{ json: { valid: false, error: `Nom de service invalide : "${service}"` } }];
}

const entry = CATALOG[metric];
return [{ json: { valid: true, metric, service, unit: entry.unit, description: entry.description, query: entry.query.replaceAll('{service}', service) } }];
