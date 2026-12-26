// Agent action, étape 2 : prépare le texte du formulaire. L'état mesuré est séparé de la
// justification, qui est un texte libre non vérifié : il est échappé pour qu'une demande
// ne puisse pas insérer de lien ou de mise en page trompeuse sous les yeux de l'approbateur.
const req = $('Valider la demande').first().json;
const state = $('Mesurer l\'état').first().json;
const escape = (s) => s.replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`).replace(/\s+/g, ' ');

return [{ json: {
  id: Number($input.first().json.id),
  deadline: Date.now() + req.expiresInS * 1000,
  description: [
    `Demande n° ${$input.first().json.id} : redémarrer le conteneur ${req.container}.`,
    `État mesuré (Prometheus) : ${escape(String(state.summary ?? 'indisponible'))}`,
    `Justification du demandeur, non vérifiée : « ${escape(req.justification)} »`,
    'Sans réponse avant expiration, la demande est refusée.',
  ].join('<br><br>'),
} }];
