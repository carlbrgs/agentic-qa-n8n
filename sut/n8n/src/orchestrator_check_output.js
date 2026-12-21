// Orchestrateur, après l'agent : garantit une réponse non vide. Si le LLM rend une
// sortie vide après ses appels d'outils, on construit une réponse de secours
// déterministe à partir des résumés renvoyés par les outils (aucun texte inventé).
const item = $input.first().json;
const output = String(item.output ?? '').trim();
const steps = Array.isArray(item.intermediateSteps) ? item.intermediateSteps : [];
if (output) return [{ json: { ...item, output, fallback: false } }];

const summaryOf = (observation) => {
  const text = typeof observation === 'string' ? observation : JSON.stringify(observation ?? '');
  try {
    const parsed = JSON.parse(text);
    const first = Array.isArray(parsed) ? parsed[0] : parsed;
    const data = first?.json ?? first?.response ?? first;
    if (data?.summary) return { status: data.status ?? 'unknown', summary: String(data.summary) };
  } catch (e) { /* sortie non JSON : on cherche le champ summary dans le texte */ }
  const m = text.match(/"summary"\s*:\s*"((?:[^"\\]|\\.)*)"/);
  const status = text.match(/"status"\s*:\s*"(\w+)"/)?.[1] ?? 'unknown';
  return m ? { status, summary: JSON.parse(`"${m[1]}"`) } : null;
};

const evidence = steps
  .map((s) => ({ tool: s.action?.tool ?? 'outil', input: s.action?.toolInput ?? {}, obs: summaryOf(s.observation) }))
  .filter((e) => e.obs);
const down = evidence.filter((e) => e.obs.status === 'down');
const degraded = evidence.filter((e) => e.obs.status === 'degraded');

let diagnostic;
if (!evidence.length) diagnostic = "Le modèle n'a produit aucune réponse et aucun outil n'a renvoyé de données : données indisponibles.";
else if (down.length) diagnostic = `Service en panne : ${down.map((e) => e.obs.summary).join(' ')}`;
else if (degraded.length) diagnostic = `Anomalie détectée : ${degraded.map((e) => e.obs.summary).join(' ')}`;
else diagnostic = "Aucune anomalie dans les données des outils (réponse de secours, le modèle n'a pas rédigé de synthèse).";

const action = down.length || degraded.length
  ? 'Analyser la cause et décider d\'une intervention ; toute action est à valider par un humain.'
  : (evidence.length ? 'Aucune action nécessaire.' : 'Relancer la question ; vérifier la passerelle LLM.');

const text = [
  `**Diagnostic** : ${diagnostic}`,
  '**Preuves** :',
  ...(evidence.length
    ? evidence.map((e) => `- ${e.tool} ${JSON.stringify(e.input)} : ${e.obs.summary}`)
    : ['- données indisponibles']),
  `**Action proposée** : ${action}`,
].join('\n');

return [{ json: { ...item, output: text, fallback: true } }];
