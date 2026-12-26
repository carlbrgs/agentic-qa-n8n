// Agent action, étape 4 : résultat du redémarrage, tel que renvoyé par l'API Docker (204 = fait).
const { id } = $('Lire la décision').first().json;
const res = $input.first().json;
const ok = res.statusCode === 204;
const detail = res.error?.message ?? res.error ?? `HTTP ${res.statusCode}`;
return [{ json: { id, ok, result: ok ? 'redémarré' : `échec : ${String(detail).slice(0, 200)}` } }];
