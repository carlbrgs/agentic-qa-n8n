// Orchestrateur : accepte une question libre ({ question, service }) ou un payload
// Alertmanager ({ alerts: [...] }) et produit une question unique pour l'agent.
const body = $input.first().json.body ?? {};

if (Array.isArray(body.alerts) && body.alerts.length > 0) {
  const firing = body.alerts.filter((a) => a.status !== 'resolved');
  const alerts = firing.length ? firing : body.alerts;
  const a = alerts[0];
  const service = a.labels?.job ?? a.labels?.container ?? 'demo-app';
  const names = alerts.map((x) => `${x.labels?.alertname ?? 'alerte'} (${x.status ?? 'firing'})`).join(', ');
  return [{ json: {
    source: 'alert',
    service,
    question: `Alertes reçues : ${names}. Service concerné : ${service}. Début : ${a.startsAt ?? 'inconnu'}. `
      + `Résumé : ${a.annotations?.summary ?? 'aucun'}. Diagnostique la cause probable avec les outils et propose une action.`,
  } }];
}

const question = String(body.question ?? '').trim().slice(0, 2000);
if (!question) {
  return [{ json: { source: 'question', service: null, question: 'Aucune question reçue. Réponds simplement que la requête est vide.' } }];
}
return [{ json: { source: 'question', service: body.service ?? null, question } }];
