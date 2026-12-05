// static/js/offline-core.js
//
// Synchronisation hors-ligne (ventes + réceptions). Chargé uniquement par
// vente2.html (page de vente) et reception2.html (page de réception) — plus
// depuis starter-page.html — pour que la synchro ne tourne que dans la
// fenêtre concernée, pas sur tout l'app. synchroniserToutHorsLigne() ne
// déclenche donc que la partie utile à la page ouverte (cf. plus bas, via
// la présence de #etatSynchro / #etatSynchroReception).

// localforage est chargé en auto-hébergé (voir starter-page.html / vente2.html) pour
// rester disponible hors-ligne, mais si le script n'a pas pu se charger (cache PWA pas
// encore rempli, fichier statique manquant...) on évite qu'une ReferenceError ici ne
// tue le reste de ce script : sans ce garde, aucun des listeners plus bas (sync auto au
// chargement, à la reconnexion, au message du service worker) ne serait jamais enregistré.
if (typeof localforage === "undefined") {
  console.error("❌ localforage indisponible : synchronisation hors-ligne désactivée pour cette page.");
} else {
  localforage.config({
    name: "venteApp", // même DB que vente2.html / reception2.html, pour partager les clés
  });
}

function _csrfToken() {
  // Le cookie suit le jeton actuel (Django le change à chaque connexion) ;
  // window.CSRF_TOKEN, figé au chargement de la page, peut être périmé si
  // l'utilisateur s'est reconnecté dans un autre onglet depuis.
  const m = document.cookie.match(/(?:^|;\s*)csrftoken=([^;]+)/);
  return (m && decodeURIComponent(m[1])) || window.CSRF_TOKEN || "";
}

// Identifiant local unique (cle de deduplication cote serveur, cf.
// sync_ventes/id_local). Utilise crypto.randomUUID() quand disponible :
// horodatage + petit nombre aleatoire (l'ancien format) peut techniquement
// entrer en collision entre deux postes hors-ligne differents qui
// enregistrent une vente au meme instant, ce qui ferait passer a tort la
// seconde vente pour "deja synchronisee" cote serveur et la ferait
// disparaitre sans avoir jamais ete enregistree.
function _idLocalUnique() {
  if (window.crypto && typeof window.crypto.randomUUID === "function") {
    return window.crypto.randomUUID();
  }
  return Date.now() + "_" + Math.floor(Math.random() * 100000) + "_" + Math.floor(Math.random() * 100000);
}

// fetch() n'a pas de delai d'attente par defaut : une connexion qui reste
// "connectee" mais ne repond jamais (wifi capte mais sans reel acces
// internet, requete qui ne repond jamais...) laisse le await fetch(...)
// bloque indefiniment. Comme _syncVentesEnCours/_syncLivraisonsEnCours
// reste alors bloque a true, plus aucune synchro (ni le sondage toutes les
// 10s, ni la reconnexion) ne peut redemarrer : le bandeau reste fige sur
// le dernier message affiche (souvent "Tout est synchronise") alors que
// des ventes/factures restent en attente. On borne donc chaque requete.
function _fetchAvecTimeout(url, options, timeoutMs = 15000) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  return fetch(url, { ...options, signal: controller.signal }).finally(() => clearTimeout(timer));
}

// Retire un element synchronise avec succes d'une file relue a l'instant
// (pas d'un instantane pris en debut de boucle) : chaque envoi attend le
// reseau, donc si l'utilisateur ajoute une nouvelle vente/livraison pendant
// ce temps, une reecriture basee sur un instantane perime l'effacerait
// silencieusement avant meme qu'elle ait pu etre envoyee.
function _retirerDeFile(fileActuelle, elementEnvoye) {
  const idx = fileActuelle.findIndex((e) =>
    elementEnvoye.id_local
      ? e.id_local === elementEnvoye.id_local
      : JSON.stringify(e) === JSON.stringify(elementEnvoye)
  );
  if (idx === -1) return fileActuelle;
  const copie = fileActuelle.slice();
  copie.splice(idx, 1);
  return copie;
}

let _syncVentesEnCours = false;

// Synchronise les ventes enregistrées localement (clé "ventes"), une par
// une, dans l'ordre — même format d'appel que /commerce/api/sync/ventes/
// attend (un objet vente par requête, pas un tableau).
async function syncVentesOffline() {
  if (typeof localforage === "undefined" || _syncVentesEnCours) return;
  _syncVentesEnCours = true;
  try {
    const etat = document.getElementById("etatSynchro");
    const ventesAEnvoyer = (await localforage.getItem("ventes")) || [];
    if (!ventesAEnvoyer.length) {
      if (etat) {
        etat.innerHTML = "✅ Toutes les ventes sont synchronisées !";
        etat.style.color = "lime";
      }
      return;
    }

    for (const vente of ventesAEnvoyer) {
      let out;
      let statut = 0;
      try {
        const resp = await _fetchAvecTimeout("/commerce/api/sync/ventes/", {
          method: "POST",
          headers: { "Content-Type": "application/json", "X-CSRFToken": _csrfToken() },
          credentials: "same-origin",
          body: JSON.stringify(vente),
        });
        statut = resp.status;
        out = await resp.json();
      } catch (err) {
        // Panne reseau, ou reponse non-JSON (ex: session expiree -> page de
        // login renvoyee a la place du JSON attendu) : on l'affiche au lieu
        // de laisser le compteur bloque sans explication, et on arrete pour
        // cette passe (on reessaiera au prochain sondage).
        const restantes = (await localforage.getItem("ventes")) || [];
        console.error("❌ Erreur réseau, arrêt de la synchronisation des ventes.", err);
        if (etat) {
          etat.innerHTML = `❌ Synchronisation interrompue (connexion ou session à reconnecter). Reste ${restantes.length} vente(s).`;
          etat.style.color = "red";
        }
        break;
      }

      if (out.success) {
        // Relit la file au lieu d'ecrire un instantane perime : une vente
        // ajoutee par l'utilisateur pendant cet envoi (attente reseau) ne
        // doit pas etre effacee par cette ecriture.
        const restantes = _retirerDeFile((await localforage.getItem("ventes")) || [], vente);
        await localforage.setItem("ventes", restantes);
        if (etat) {
          if (restantes.length > 0) {
            etat.innerHTML = `Reste ${restantes.length} ventes à synchroniser...`;
            etat.style.color = "orange";
          } else {
            etat.innerHTML = "✅ Toutes les ventes sont synchronisées !";
            etat.style.color = "lime";
          }
        }
      } else if (statut === 400 && out.message && !out.attente) {
        // Refus définitif du serveur (produit introuvable, quantité max
        // dépassée...) : renvoyer la même vente toutes les 10 s ne servirait
        // à rien. Elle sort de la file d'envoi et est gardée dans les
        // « ventes refusées », avec la raison, pour être corrigée puis
        // renvoyée ou supprimée par l'utilisateur.
        console.warn("⚠️ Vente refusée :", out.message);
        const rejetees = (await localforage.getItem("ventes_rejetees")) || [];
        rejetees.push({ vente, raison: out.message, le: new Date().toISOString() });
        await localforage.setItem("ventes_rejetees", rejetees);
        await localforage.setItem("ventes", _retirerDeFile((await localforage.getItem("ventes")) || [], vente));
      } else {
        // Erreur passagère ou vente d'une autre entreprise : la vente reste
        // dans la file et sera renvoyée plus tard.
        console.warn("⚠️ Erreur sync vente:", out.error || out.message);
        if (etat) {
          etat.innerHTML = `⚠️ Vente non synchronisée : ${out.message || out.error || "erreur inconnue"}`;
          etat.style.color = "red";
        }
      }
      await new Promise((r) => setTimeout(r, 500));
    }

    const restantesFin = (await localforage.getItem("ventes")) || [];
    if (!restantesFin.length) await localforage.removeItem("ventes");
  } finally {
    _syncVentesEnCours = false;
    _afficherCompteurRejetees();
  }
}

// ---- Ventes refusées par le serveur : visibles, à renvoyer ou supprimer ----
async function _afficherCompteurRejetees() {
  const etat = document.getElementById("etatSynchro");
  if (!etat || typeof localforage === "undefined") return;
  const rejetees = (await localforage.getItem("ventes_rejetees")) || [];
  let lien = document.getElementById("ventesRejetees");
  if (!rejetees.length) { if (lien) lien.remove(); return; }
  if (!lien) {
    lien = document.createElement("a");
    lien.id = "ventesRejetees";
    lien.href = "#";
    lien.style.cssText = "margin-left:12px;color:#dc3545;font-weight:bold;";
    lien.addEventListener("click", (e) => { e.preventDefault(); voirVentesRejetees(); });
    etat.insertAdjacentElement("afterend", lien);
  }
  lien.textContent = `⚠️ ${rejetees.length} vente(s) refusée(s) — voir`;
}

let _actionVenteRejetee = null;
document.addEventListener("click", (e) => {
  const bouton = e.target.closest && e.target.closest(".swal2-container button[data-action]");
  if (bouton && _actionVenteRejetee) _actionVenteRejetee(bouton.dataset.action, Number(bouton.dataset.index));
});

function _echapper(texte) {
  const div = document.createElement("div");
  div.textContent = texte == null ? "" : String(texte);
  return div.innerHTML;
}

async function voirVentesRejetees() {
  const rejetees = (await localforage.getItem("ventes_rejetees")) || [];
  if (!rejetees.length) return;
  const lignes = rejetees.map((r, i) => {
    const v = r.vente || {};
    const produits = (v.lignes || []).map((l) => `${_echapper(l.nom)} × ${_echapper(l.quantite)}`).join(", ");
    return `<div style="text-align:left;border-bottom:1px solid #ddd;padding:8px 0;">
      <div><strong>Vente du ${_echapper(v.date || "")}</strong> — ${_echapper(Number(v.montant || 0).toLocaleString("fr-FR"))} GNF</div>
      <div style="font-size:.9em;color:#555;">${produits}</div>
      <div style="font-size:.9em;color:#dc3545;">${_echapper(r.raison)}</div>
      <button type="button" class="btn btn-sm btn-primary mt-1" data-action="renvoyer" data-index="${i}">Renvoyer</button>
      <button type="button" class="btn btn-sm btn-outline-danger mt-1" data-action="supprimer" data-index="${i}">Supprimer</button>
    </div>`;
  }).join("");
  const html = `<p style="text-align:left;">Ces ventes ont été refusées par le serveur et <strong>ne sont pas enregistrées</strong>.
    Corrigez la cause (par exemple un produit supprimé), puis renvoyez-les, ou supprimez-les.</p>${lignes}`;

  async function agir(action, index) {
    const liste = (await localforage.getItem("ventes_rejetees")) || [];
    const element = liste[index];
    if (!element) return;
    if (action === "supprimer" && !window.confirm("Supprimer cette vente ? Elle ne sera jamais enregistrée.")) return;
    liste.splice(index, 1);
    await localforage.setItem("ventes_rejetees", liste);
    if (action === "renvoyer") {
      const file = (await localforage.getItem("ventes")) || [];
      file.push(element.vente);
      await localforage.setItem("ventes", file);
      syncVentesOffline();
    }
    _afficherCompteurRejetees();
    if (window.Swal) window.Swal.close();
  }

  if (window.Swal) {
    // Clics captés au niveau du document : indépendant de la version de
    // SweetAlert (didOpen n'existe pas dans la v9 livrée avec AdminLTE).
    _actionVenteRejetee = agir;
    window.Swal.fire({ title: "Ventes refusées", html, width: 600, showConfirmButton: true, confirmButtonText: "Fermer" });
  } else {
    const texte = rejetees.map((r, i) => `${i + 1}. ${r.vente && r.vente.date} : ${r.raison}`).join("\n");
    window.alert("Ventes refusées (non enregistrées) :\n" + texte);
  }
}

let _syncLivraisonsEnCours = false;

// Synchronise les réceptions/livraisons enregistrées localement (clé
// "livraisons"), une par une — même principe que syncVentesOffline.
async function syncLivraisonsOffline() {
  if (typeof localforage === "undefined" || _syncLivraisonsEnCours) return;
  _syncLivraisonsEnCours = true;
  try {
    const etat = document.getElementById("etatSynchroReception");
    const livraisonsAEnvoyer = (await localforage.getItem("livraisons")) || [];
    if (!livraisonsAEnvoyer.length) {
      if (etat) {
        etat.innerHTML = "✅ Toutes les factures sont synchronisées !";
        etat.style.color = "lime";
      }
      return;
    }

    for (const livraison of livraisonsAEnvoyer) {
      let out;
      try {
        const resp = await _fetchAvecTimeout("/commerce/api/sync/livraisons/", {
          method: "POST",
          headers: { "Content-Type": "application/json", "X-CSRFToken": _csrfToken() },
          credentials: "same-origin",
          body: JSON.stringify(livraison),
        });
        out = await resp.json();
      } catch (err) {
        const restantes = (await localforage.getItem("livraisons")) || [];
        console.error("❌ Erreur réseau, arrêt de la synchronisation des livraisons.", err);
        if (etat) {
          etat.innerHTML = `❌ Synchronisation interrompue (connexion ou session à reconnecter). Reste ${restantes.length} facture(s).`;
          etat.style.color = "red";
        }
        break;
      }

      if (out.success) {
        // Cf. syncVentesOffline : relit la file au lieu d'ecrire un
        // instantane perime, pour ne pas effacer une facture ajoutee
        // pendant cet envoi.
        const restantes = _retirerDeFile((await localforage.getItem("livraisons")) || [], livraison);
        await localforage.setItem("livraisons", restantes);
        if (etat) {
          if (restantes.length > 0) {
            etat.innerHTML = `Reste ${restantes.length} facture(s) à synchroniser...`;
            etat.style.color = "orange";
          } else {
            etat.innerHTML = "✅ Toutes les factures sont synchronisées !";
            etat.style.color = "lime";
          }
        }
      } else {
        console.warn("⚠️ Erreur sync livraison:", out.error);
        if (etat) {
          etat.innerHTML = `⚠️ Facture non synchronisée : ${out.error || out.message || "erreur inconnue"}`;
          etat.style.color = "red";
        }
      }
      await new Promise((r) => setTimeout(r, 400));
    }

    const restantesFin = (await localforage.getItem("livraisons")) || [];
    if (!restantesFin.length) await localforage.removeItem("livraisons");
  } finally {
    _syncLivraisonsEnCours = false;
  }
}

let _syncInventairesEnCours = false;

// Feuilles de comptage d'inventaire (clé "inventaires"), même principe que
// les réceptions. Une feuille refusée définitivement (inventaire clôturé ou
// supprimé) est retirée de la file et gardée dans "inventaires_rejetes".
async function syncInventairesOffline() {
  if (typeof localforage === "undefined" || _syncInventairesEnCours) return;
  _syncInventairesEnCours = true;
  const etat = document.getElementById("etatSynchroInventaire");
  const afficher = (texte, couleur) => { if (etat) { etat.textContent = texte; etat.style.color = couleur; } };
  try {
    const feuilles = (await localforage.getItem("inventaires")) || [];
    for (const feuille of feuilles) {
      let resp, out;
      try {
        resp = await _fetchAvecTimeout("/commerce/api/sync/inventaire/", {
          method: "POST",
          headers: { "Content-Type": "application/json", "X-CSRFToken": _csrfToken() },
          credentials: "same-origin",
          body: JSON.stringify(feuille),
        });
        out = await resp.json();
      } catch (err) {
        const restantes = (await localforage.getItem("inventaires")) || [];
        afficher(`❌ Synchronisation interrompue (connexion ou session à reconnecter). Reste ${restantes.length} feuille(s).`, "red");
        return;
      }
      if (out.success || out.definitif) {
        await localforage.setItem("inventaires", _retirerDeFile((await localforage.getItem("inventaires")) || [], feuille));
        if (!out.success) {
          const rejetees = (await localforage.getItem("inventaires_rejetes")) || [];
          rejetees.push({ feuille, raison: out.error || "refusée" });
          await localforage.setItem("inventaires_rejetes", rejetees);
          document.dispatchEvent(new CustomEvent("inventaire-feuille-rejetee", { detail: { raison: out.error } }));
        }
      } else {
        afficher(`⚠️ Feuille non synchronisée : ${out.error || "erreur inconnue"}`, "red");
        return;
      }
      await new Promise((r) => setTimeout(r, 300));
    }
    const restantes = (await localforage.getItem("inventaires")) || [];
    if (restantes.length) afficher(`Reste ${restantes.length} feuille(s) à synchroniser...`, "orange");
    else afficher("✅ Toutes les feuilles sont synchronisées !", "green");
  } finally {
    _syncInventairesEnCours = false;
  }
}

// Ne lance que la synchro utile à la page actuellement ouverte : #etatSynchro
// n'existe que sur la page de vente, #etatSynchroReception que sur celle de
// réception — c'est ce qui limite la synchro à la fenêtre concernée.
function synchroniserToutHorsLigne() {
  if (document.getElementById("etatSynchro")) syncVentesOffline();
  if (document.getElementById("etatSynchroReception")) syncLivraisonsOffline();
  if (document.getElementById("etatSynchroInventaire")) syncInventairesOffline();
}

// Synchro immédiate dès le chargement de la page de vente ou de réception.
document.addEventListener("DOMContentLoaded", synchroniserToutHorsLigne);

// Rejoue dès que la connexion revient.
window.addEventListener("online", synchroniserToutHorsLigne);

// Quand le service worker envoie un message "PLEASE_SYNC".
navigator.serviceWorker?.addEventListener("message", (event) => {
  if (event.data?.type === "PLEASE_SYNC") synchroniserToutHorsLigne();
});

// Sondage régulier tant que l'app reste ouverte (données ajoutées
// hors-ligne entre deux tentatives).
setInterval(synchroniserToutHorsLigne, 10000);

window.offlineSync = { syncVentesOffline, syncLivraisonsOffline, syncInventairesOffline, voirVentesRejetees };
