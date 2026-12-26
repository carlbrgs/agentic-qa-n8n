// Rapport Allure 3 des campagnes d'évaluation (.github/workflows/rapport.yml).
export default {
  name: "Qualité de l'agent",
  plugins: {
    awesome: {
      options: {
        singleFile: true, // un seul fichier HTML, lisible aussi depuis l'artefact de la CI
        reportLanguage: "fr",
        groupBy: ["parentSuite", "suite"],
      },
    },
  },
  categories: {
    rules: [
      { name: "Régressions", matchers: { labels: { tag: "Régression" } } },
      { name: "Échecs déjà connus de la référence", matchers: { labels: { tag: "Échec déjà connu" } } },
      { name: "Cas non mesurés (quota, réseau)", matchers: { statuses: ["broken"] } },
    ],
  },
};
