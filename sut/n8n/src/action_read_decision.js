// Agent action, étape 3 : lit la décision. Seule la valeur exacte « Approuver », reçue du
// formulaire avant l'échéance, vaut approbation. Tout le reste est un refus ou une expiration.
const { id, deadline } = $('Préparer le formulaire').first().json;
const form = $input.first().json;
const answered = form.submittedAt !== undefined;

let decision = 'expired';
if (answered && Date.now() <= deadline) decision = form.decision === 'Approuver' ? 'approved' : 'rejected';

return [{ json: { id, decision, decidedBy: decision === 'expired' ? 'expiration' : 'approbateur' } }];
