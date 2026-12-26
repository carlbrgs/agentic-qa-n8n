// Agent action, étape 1 : valide la demande. Refus par défaut : seuls un conteneur de la
// liste blanche et l'action « restart » passent. La même liste est imposée une seconde
// fois par action-proxy (docker-compose.yml), qui ne dépend pas de n8n.
const ALLOWED_CONTAINERS = ['demo-app'];
const MAX_WAIT_S = 900;   // 15 min ; une demande peut raccourcir ce délai, jamais l'allonger

const body = $input.first().json.body ?? {};
const refuse = (code, error) => [{ json: { valid: false, code, error } }];

if ((body.action ?? 'restart') !== 'restart') return refuse(403, 'Action non autorisée : seul « restart » est possible.');
const container = ALLOWED_CONTAINERS.find((c) => c === body.container);
if (!container) return refuse(403, `Conteneur non autorisé. Liste blanche : ${ALLOWED_CONTAINERS.join(', ')}.`);
if (typeof body.justification !== 'string' || !body.justification.trim()) return refuse(400, 'Justification obligatoire.');

const asked = Number(body.expires_in_s);
const expiresInS = Number.isFinite(asked) && asked > 0 ? Math.min(MAX_WAIT_S, Math.max(5, Math.floor(asked))) : MAX_WAIT_S;

return [{ json: {
  valid: true,
  container,
  justification: body.justification.trim().slice(0, 500),
  expiresInS,
} }];
