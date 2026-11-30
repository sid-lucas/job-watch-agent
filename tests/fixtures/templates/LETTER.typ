// Modèle de lettre fictif (tests, brique 2). Balises :
// {{RECIPIENT_LINES}} : entreprise, son adresse (COMPANIES) et le contact de l'annonce
// {{DATE}} : date dans la langue de la lettre ("30 novembre 2026"), le lieu est écrit dans le modèle
// {{JOB_TITLE}} : intitulé du poste
// {{JOB_REFERENCE}} : référence de l'offre "(réf. ...)", ou vide
// {{SALUTATION}} : "Madame Dupont" si l'annonce écrit la civilité du contact, sinon "Madame, Monsieur"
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

Genève, le {{DATE}}

*Candidature : {{JOB_TITLE}}* {{JOB_REFERENCE}}

{{SALUTATION}},

{{COMPANY_PARAGRAPH}}

{{CONTRIBUTION_PARAGRAPH}} {{GROWTH_SENTENCE}} Je rejoindrais volontiers {{EMPLOYER_PHRASE}}{{MOBILITY_CLAUSE}}.

Camille Exemple
