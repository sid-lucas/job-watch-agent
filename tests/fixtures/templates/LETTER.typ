// Modèle de lettre fictif (tests, brique 2). Balises :
// {{RECIPIENT_LINES}} : lignes de l'adresse du destinataire
// {{DATE}} : lieu et date
// {{JOB_TITLE}} : intitulé du poste
// {{JOB_REFERENCE}} : référence de l'offre, ou vide
// {{EMPLOYER_PHRASE}} : "votre banque", "votre entreprise"...
// {{COMPANY_PARAGRAPH}} : pourquoi cette entreprise
// {{CONTRIBUTION_PARAGRAPH}} : ce que j'apporte au poste
// {{GROWTH_SENTENCE}} : ce que je veux apprendre
// {{MOBILITY_CLAUSE}} : mobilité, ou vide
#set page(paper: "a4", margin: 2.5cm)
#set text(lang: "fr", size: 11pt)

Camille Exemple \
Genève

{{RECIPIENT_LINES}}

{{DATE}}

*Candidature : {{JOB_TITLE}}* {{JOB_REFERENCE}}

Madame, Monsieur,

{{COMPANY_PARAGRAPH}}

{{CONTRIBUTION_PARAGRAPH}} {{GROWTH_SENTENCE}} Je rejoindrais volontiers {{EMPLOYER_PHRASE}}{{MOBILITY_CLAUSE}}.

Camille Exemple
