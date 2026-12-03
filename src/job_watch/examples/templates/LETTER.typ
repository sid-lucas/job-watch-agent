// Modèle de lettre fictif (tests, brique 2). Balises :
// {{RECIPIENT_LINES}} : entreprise et son adresse (COMPANIES)
// {{DATE}} : date dans la langue de la lettre ("30 novembre 2026"), le lieu est écrit dans le modèle
// {{JOB_TITLE}} : intitulé du poste
// {{JOB_REFERENCE}} : " (réf. ...)" avec son espace devant, ou vide
// {{EMPLOYER_PHRASE}} : "votre banque", "votre entreprise"...
// {{COMPANY_PARAGRAPH}} : pourquoi cette entreprise
// {{CONTRIBUTION_PARAGRAPH}} : ce que j'apporte au poste
// {{GROWTH_SENTENCE}} : ce que je veux apprendre
#set page(paper: "a4", margin: 2.5cm)
#set text(lang: "fr", size: 11pt)

Camille Exemple \
Genève

{{RECIPIENT_LINES}}

Genève, le {{DATE}}

Madame, Monsieur,

Je vous adresse ma candidature pour le poste «{{JOB_TITLE}}»{{JOB_REFERENCE}} au sein de {{EMPLOYER_PHRASE}}.

{{COMPANY_PARAGRAPH}}

{{CONTRIBUTION_PARAGRAPH}} {{GROWTH_SENTENCE}} Je rejoindrais volontiers {{EMPLOYER_PHRASE}}.

Camille Exemple
