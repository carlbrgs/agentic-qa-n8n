// Agent monitoring : entrée refusée (clé hors catalogue ou service invalide).
return [{ json: { status: 'unknown', summary: $input.first().json.error, evidence: [] } }];
