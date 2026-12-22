/**
 * ⏰ Minuteur du Wall Street de Théo
 *
 * GitHub lance tes programmes avec des heures de retard. Ce script tourne chez Google :
 * toutes les 5 minutes, il regarde l'heure et lance ce qui doit l'être.
 *
 * Installation, une seule fois :
 *   1. Paramètres du projet > Propriétés du script : ajoute CLE_GITHUB, avec ta clé GitHub comme valeur.
 *      (Ne colle jamais la clé dans ce code.)
 *   2. Dans l'éditeur, choisis « installer » en haut, puis « Exécuter ».
 * Pour tout arrêter : choisis « arreter », puis « Exécuter ».
 */

// Heure de Paris, été comme hiver. Jours : 1 = lundi, 2 = mardi... 7 = dimanche.
// Tu peux changer ou ajouter des heures : enregistre, c'est pris en compte tout de suite.
const PROGRAMMES = [
  { nom: "E-mail du matin", fichier: "main.yml", jours: [1, 2, 3, 4, 5], heures: ["07:00"] },
  { nom: "Alertes", fichier: "alerts.yml", jours: [1, 2, 3, 4, 5], heures: ["11:00", "15:45", "17:50", "22:15"] },
  { nom: "Bilan de la semaine", fichier: "weekly.yml", jours: [7], heures: ["19:00"] },
];

const DEPOT = "theocharlot2000-lgtm/Le-Wall-Street-de-Th-o-";
const RATTRAPAGE = 90;  // si GitHub ne répond pas, on réessaie toutes les 5 minutes pendant ce temps (en minutes)
const NOMS_DES_JOURS = ["lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche"];

function installer() {
  PROGRAMMES.forEach((p) => p.heures.forEach(minutes_));  // une heure mal écrite se voit tout de suite
  const souci = appelerGitHub_("alerts.yml", "essai-de-la-cle");  // cette branche n'existe pas : rien ne se lance
  if (souci) throw new Error(souci.message);

  retirerDeclencheurs_();
  const memoire = PropertiesService.getScriptProperties();
  const t = maintenant_();
  PROGRAMMES.forEach((p) => memoire.setProperty(p.fichier, t.date + " " + t.heure));  // on ne rattrape pas le passé
  ScriptApp.newTrigger("verifier").timeBased().everyMinutes(5).create();

  const premier = appelerGitHub_("alerts.yml", "main");
  console.log("✅ Le minuteur est installé. Prochain lancement : " + prochain_(t) + ".");
  console.log(premier ? premier.message : "Pour essayer, un contrôle des alertes vient d'être lancé sur GitHub (onglet Actions).");
}

/** Appelée toutes les 5 minutes par Google. */
function verifier() {
  const verrou = LockService.getScriptLock();
  if (!verrou.tryLock(5000)) return;  // le contrôle précédent n'est pas terminé
  const soucis = [];
  try {
    const memoire = PropertiesService.getScriptProperties();
    const t = maintenant_();
    PROGRAMMES.filter((p) => p.jours.indexOf(t.jour) !== -1).forEach((p) => {
      const dernier = memoire.getProperty(p.fichier) || "";  // dernier lancement, par exemple « 2026-12-23 07:02 »
      const dejaFait = dernier.slice(0, 10) === t.date ? minutes_(dernier.slice(11)) : -1;
      const retards = p.heures
        .map(minutes_)
        .filter((m) => m > dejaFait && m <= t.minutes)
        .map((m) => t.minutes - m)
        .filter((retard) => retard <= RATTRAPAGE);
      if (!retards.length) return;

      const souci = appelerGitHub_(p.fichier, "main");
      if (souci && souci.passager && Math.min.apply(null, retards) <= RATTRAPAGE - 5) {
        console.warn(p.nom + " : " + souci.message + " Nouvel essai dans 5 minutes.");
        return;
      }
      memoire.setProperty(p.fichier, t.date + " " + t.heure);
      if (souci) soucis.push(p.nom + " : " + souci.message);
      else console.log(p.nom + " : lancé à " + t.heure + ".");
    });
  } finally {
    verrou.releaseLock();
  }
  if (soucis.length) throw new Error(soucis.join(" "));  // Google t'envoie alors un e-mail avec ce message
}

function arreter() {
  retirerDeclencheurs_();
  console.log("Minuteur arrêté. GitHub reprend seul, avec ses retards. Pour relancer : « installer ».");
}

// --- Le reste ne se lance pas à la main ------------------------------------------------

function retirerDeclencheurs_() {
  ScriptApp.getProjectTriggers().forEach((d) => ScriptApp.deleteTrigger(d));
}

/** Demande à GitHub de lancer un programme. Renvoie null si c'est fait, sinon le souci rencontré. */
function appelerGitHub_(fichier, branche) {
  const cle = (PropertiesService.getScriptProperties().getProperty("CLE_GITHUB") || "").trim();
  if (!cle) {
    return { message: "Il manque ta clé GitHub. Va dans Paramètres du projet > Propriétés du script, et ajoute CLE_GITHUB avec ta clé comme valeur." };
  }
  let code = 0;
  try {
    code = UrlFetchApp.fetch("https://api.github.com/repos/" + DEPOT + "/actions/workflows/" + fichier + "/dispatches", {
      method: "post",
      contentType: "application/json",
      headers: { Authorization: "Bearer " + cle, Accept: "application/vnd.github+json" },
      payload: JSON.stringify({ ref: branche, inputs: { programme: "true" } }),
      muteHttpExceptions: true,
    }).getResponseCode();
  } catch (e) {
    // GitHub injoignable : code reste à 0
  }
  if (code === 200 || code === 204) return null;
  if (code === 422 && branche !== "main") return null;  // clé acceptée, branche d'essai inconnue : tout va bien
  if (code === 401) return { message: "GitHub refuse ta clé : elle est expirée, supprimée ou mal copiée. Crées-en une nouvelle et remplace CLE_GITHUB." };
  if (code === 403 || code === 404) {
    return { message: "Ta clé GitHub n'a pas le droit de lancer tes programmes. Il lui faut le dépôt " + DEPOT.split("/")[1] + " et le droit « Actions : Read and write »." };
  }
  if (code === 422) return { message: "GitHub ne peut pas lancer " + fichier + " (programme modifié ou désactivé)." };
  return { message: "GitHub ne répond pas" + (code ? " correctement (code " + code + ")." : "."), passager: true };
}

function maintenant_() {
  const instant = new Date();
  const lire = (format) => Utilities.formatDate(instant, "Europe/Paris", format);
  const heure = lire("HH:mm");
  return { date: lire("yyyy-MM-dd"), jour: Number(lire("u")), heure: heure, minutes: minutes_(heure) };
}

/** « 07:00 », « 7:00 » ou « 7h » -> nombre de minutes depuis minuit. */
function minutes_(heure) {
  const lu = /^\s*(\d{1,2})\s*[:hH]\s*(\d{2})?\s*$/.exec(heure);
  if (!lu || Number(lu[1]) > 23 || Number(lu[2] || 0) > 59) throw new Error("Heure illisible : « " + heure + " ». Écris par exemple 07:00.");
  return Number(lu[1]) * 60 + Number(lu[2] || 0);
}

function prochain_(t) {
  for (let plus = 0; plus <= 7; plus++) {
    const jour = ((t.jour - 1 + plus) % 7) + 1;
    const suite = [];
    PROGRAMMES.filter((p) => p.jours.indexOf(jour) !== -1).forEach((p) => p.heures.forEach((h) => {
      if (plus > 0 || minutes_(h) > t.minutes) suite.push({ nom: p.nom, heure: h, minutes: minutes_(h) });
    }));
    if (suite.length) {
      suite.sort((a, b) => a.minutes - b.minutes);
      return suite[0].nom + ", " + (plus === 0 ? "aujourd'hui" : NOMS_DES_JOURS[jour - 1]) + " à " + suite[0].heure;
    }
  }
  return "aucun";
}
