# Cahier des charges — Intégration Home Assistant 2N IP Intercom (v2)

| | |
|---|---|
| **Projet** | `ha-2n-intercom` — refonte de l'intégration `twon_intercom` → nouveau domaine `two_n` |
| **Version du document** | 0.6 |
| **Date** | 5 décembre 2026 |
| **Statut** | Validé — décisions en §10 |

---

## 1. Contexte

L'intégration actuelle (v1.0.0) permet de piloter un parlophone 2N via son API HTTP
(`/api/...`). Elle a été écrite rapidement et ne respecte ni les conventions récentes de
Home Assistant, ni toujours le contrat réel de l'API 2N. Plusieurs plateformes sont
inutilisables en l'état.

L'objectif est de **réécrire l'intégration** sur des bases saines : code propre, testé,
conforme aux bonnes pratiques Home Assistant (Integration Quality Scale), et réellement
utile au quotidien (sonnette, ouverture de porte, caméra) avec une **réactivité
temps réel** plutôt qu'un simple polling toutes les 30 s.

## 2. État des lieux (audit de la v1)

### 2.1 Défauts bloquants

| # | Fichier | Constat |
|---|---|---|
| A1 | `switch.py` | Contient une copie de `config_flow.py` : aucune plateforme switch n'existe, alors que `Platform.SWITCH` est chargée → erreur au démarrage de l'entrée. |
| A2 | `translations/en.json`, `fr.json` | Fichiers vides (JSON invalide). |
| A3 | `services.yaml` | Trois services déclarés (`dial`, `display_text`, `trigger_switch`) mais **aucun n'est enregistré** dans le code ; le filtre `integration: 2n_intercom` ne correspond pas au domaine `twon_intercom`. |
| A4 | `hacs.json` | `filename: 2n_intercom` erroné (le dossier est `twon_intercom`). |
| A5 | `__init__.py` | `display/text` n'existe pas dans l'API 2N (seul `display/image` existe). |

### 2.2 Non-conformités à l'API 2N

| # | Constat |
|---|---|
| B1 | Capteur « Uptime » lit `systemTime` (horodatage courant) au lieu de `upTime`. |
| B2 | Capteur « Température » lit un champ inexistant dans `system/status`. |
| B3 | `call/answer` et `call/hangup` sont appelés sans le paramètre `session` requis. |
| B4 | Les ports IO sont identifiés par un **nom** (`relay1`, `input1`…) et non un entier ; l'état n'est pas `"active"`. |
| B5 | Les réponses `{"success": false, "error": {...}}` (renvoyées avec un HTTP 200) ne sont pas détectées. |
| B6 | Seuls HTTP et Basic Auth sont gérés ; or les appareils 2N sont par défaut en **HTTPS** (certificat auto-signé) et souvent en **Digest**. |

### 2.3 Dette technique / non-conformités Home Assistant

- Schéma YAML + import (`CONFIG_SCHEMA`) : obsolète pour une intégration à config flow.
- `hass.data[DOMAIN]` au lieu de `entry.runtime_data`.
- Pas d'options flow (pourtant présent dans `strings.json`), pas de reauth, pas de reconfigure.
- `device_info` dupliqué dans chaque classe ; pas de `has_entity_name` ni de `translation_key`.
- `unique_id` construit avec un repli `"unknown"` → collisions possibles.
- `except Exception` généralisés, erreurs masquées en `debug`, `UpdateFailed` levé hors coordinateur.
- Code mort (bloc dupliqué dans `get_camera_snapshot`), appel HTTP direct depuis une entité (bouton restart).
- Bouton « Redémarrer » sans `entity_category`.
- Détection d'appel par polling 30 s : inutilisable pour une sonnette.
- Aucun test, aucune CI, pas de fichier `LICENSE` (alors que le README annonce MIT).
- README / exemples incohérents avec le domaine réel et les `entity_id` générés.

**Conclusion** : une réécriture complète est préférable à une correction incrémentale.
Seuls le nom du dépôt et le principe général sont conservés ; le domaine change (`two_n`).

## 3. Objectifs

1. **Fiabilité** : chaque entité exposée fonctionne réellement et reflète l'état de l'appareil.
2. **Temps réel** : sonnerie, appui bouton, badge, code, changement d'entrée remontés en < 1 s.
3. **Intégration native** : config flow complet, traductions FR/EN, appareils et entités
   bien catégorisés, diagnostics, actions (services) documentées.
4. **Adaptatif** : les entités sont créées selon les **capacités réelles** de l'appareil
   (`*/caps`), pas selon une liste figée.
5. **Qualité** : code typé, testé (≥ 90 % de couverture), validé en CI (hassfest, HACS, ruff, mypy).
6. **Cible Quality Scale** : niveau **Silver** complet, éléments **Gold** quand c'est pertinent.

## 4. Périmètre

### 4.1 Dans le périmètre (v2.0)

- Interphones 2N à firmware **2.30+** exposant l'API HTTP (`/api/...`) : IP Verso, IP Style,
  IP Force, IP Safety, IP Solo, IP Base, IP Uni, LTE Verso, Access Unit.
- **Matériel de référence** pour la recette : **2N IP Verso, firmware 2.50.2.76.6**.
  Les autres modèles sont « supportés au mieux » (sans validation sur appareil réel).
- Configuration via l'interface uniquement.
- Plusieurs appareils dans une même instance Home Assistant.

### 4.2 Hors périmètre (v2.0)

- Audio bidirectionnel / interphonie SIP depuis Home Assistant (relève d'un client SIP).
- Gestion de l'annuaire, des utilisateurs, badges et codes d'accès (`dir/*`).
- Mise à jour de firmware, gestion des certificats, sauvegarde de configuration.
- Moniteurs intérieurs 2N Indoor (API différente — à réévaluer plus tard).
- Configuration YAML.

## 5. Exigences fonctionnelles

Priorité : **M** = indispensable v2.0, **S** = souhaitable v2.0, **C** = version ultérieure.

### 5.1 Configuration (config flow)

| ID | Exigence | Prio |
|---|---|---|
| EF-01 | Étape utilisateur : hôte, port optionnel, vérification SSL (désactivée par défaut), nom d'utilisateur, mot de passe. **Pas de choix de protocole** : HTTPS est toujours essayé en premier, HTTP seulement si HTTPS ne répond pas. Un certificat refusé ne provoque **jamais** de repli en HTTP (erreur dédiée). Une entrée restée en HTTP retente HTTPS à chaque démarrage et y bascule dès que possible ; tant qu'elle est en HTTP, un avertissement est affiché dans les Réparations. | M |
| EF-02 | Validation de la connexion avec messages d'erreur distincts : injoignable, authentification refusée, droits API insuffisants, réponse inattendue. | M |
| EF-03 | Prise en charge **Basic et Digest** (détection automatique : Digest d'abord, Basic sinon). | M |
| EF-04 | `unique_id` = numéro de série ; refus d'un doublon ; mise à jour de l'hôte si le même appareil change d'IP. | M |
| EF-05 | Titre par défaut = nom de l'appareil (`deviceName`) sinon modèle. | M |
| EF-06 | **Reauth** lorsque les identifiants deviennent invalides. | M |
| EF-07 | **Reconfigure** (changer hôte/protocole/identifiants sans supprimer l'entrée). | S |
| EF-08 | **Options** : intervalle de polling (10–300 s, défaut 30 s), activation des événements temps réel, activation du flux vidéo RTSP. Rechargement automatique de l'entrée à la modification. | M |
| EF-09 | Découverte automatique (DHCP/zeroconf) si l'appareil s'annonce de façon exploitable. | C |

### 5.2 Appareil

| ID | Exigence | Prio |
|---|---|---|
| EF-10 | Un appareil HA par interphone : fabricant « 2N », modèle (`variant`), n° de série, versions HW/SW, `configuration_url` vers l'interface web. | M |

### 5.3 Entités

Les entités sont créées **uniquement si la capacité existe** (`switch/caps`, `io/caps`,
`camera/caps`, `log/caps`, `phone/status`…).

| ID | Plateforme | Entité | Source | Prio |
|---|---|---|---|---|
| EF-20 | `lock` ou `button` | Une entité par **switch 2N activé** (gâche / relais de porte). Monostable → `button` « Ouvrir » (action `trigger`) ; bistable → `switch`. Choix `lock` à trancher (§10). | `switch/caps`, `switch/ctrl` | M |
| EF-21 | `binary_sensor` | État actif de chaque switch 2N. | `switch/status` + événement `SwitchStateChanged` | M |
| EF-22 | `binary_sensor` | Chaque **entrée** IO (device_class configurable, ex. `door`). | `io/caps`, `io/status`, `InputChanged` | M |
| EF-23 | `switch` | Chaque **sortie** IO pilotable. | `io/ctrl`, `OutputChanged` | M |
| EF-24 | `event` | **Sonnette** (device_class `doorbell`) : déclenché à l'appui sur un bouton d'appel / appel sortant. | `KeyPressed`, `CallStateChanged` | M |
| EF-25 | `sensor` (enum) | **État d'appel** : `idle`, `ringing`, `connected`, ... ; attributs : direction, numéro distant. | `call/status`, `CallStateChanged` | M |
| EF-26 | `event` | **Accès** : code saisi, badge présenté, utilisateur authentifié, avec attribut valide/invalide (sans données sensibles en clair : pas de code PIN dans l'état). | `CodeEntered`, `CardEntered`, `UserAuthenticated` | S |
| EF-27 | `binary_sensor` | **Mouvement** (si détecteur actif), **porte ouverte trop longtemps**, **sabotage** (tamper). | événements correspondants | S |
| EF-28 | `camera` | Instantané JPEG (résolution adaptée à `camera/caps`) ; flux RTSP (`stream_source`) si activé dans les options. | `camera/snapshot`, RTSP | M |
| EF-29 | `sensor` (diagnostic) | Date de démarrage (`device_class: timestamp`, calculée depuis `upTime`). | `system/status` | M |
| EF-30 | `sensor` (diagnostic, enum) | État d'enregistrement de chaque compte SIP. | `phone/status` | S |
| EF-31 | `button` (config) | Redémarrer l'appareil. | `system/restart` | M |
| EF-32 | `button` | Raccrocher l'appel en cours ; Répondre (si pertinent pour le modèle). | `call/hangup`, `call/answer` | S |

Toutes les entités : `has_entity_name = True`, `translation_key`, icônes via `icons.json`,
`entity_category` approprié, entités de diagnostic désactivées par défaut si peu utiles.

### 5.4 Actions (services)

Déclarées dans `services.yaml`, ciblant un **appareil** du domaine `two_n`,
enregistrées dans `async_setup` (et non par entrée).

| ID | Action | Paramètres | Prio |
|---|---|---|---|
| EF-40 | `two_n.dial` | `number` | M |
| EF-41 | `two_n.hangup` | `session` (optionnel : toutes les sessions sinon) | M |
| EF-42 | `two_n.answer` | `session` (optionnel) | S |
| EF-43 | `two_n.control_switch` | `switch`, `action` (`on`/`off`/`trigger`/`lock`/`unlock`) | M |
| EF-44 | `two_n.display_image` | `image` (fichier/URL) — modèles avec écran | C |
| EF-45 | `two_n.audio_test` | — | C |

Les erreurs d'API sont remontées à l'utilisateur via `HomeAssistantError` traduisible.

### 5.5 Événements temps réel

| ID | Exigence | Prio |
|---|---|---|
| EF-50 | Abonnement au journal d'événements 2N (`log/subscribe`) puis **long-polling** (`log/pull`, timeout ≈ 30 s) dans une tâche de fond liée à l'entrée. | M |
| EF-51 | Reconnexion automatique avec backoff exponentiel (max 5 min) ; ré-abonnement si l'ID d'abonnement expire ; désabonnement propre au déchargement. | M |
| EF-52 | Chaque événement reçu met à jour les entités concernées **sans attendre le polling**. | M |
| EF-53 | Ré-émission brute sur le bus HA (`two_n_event`, avec `device_id`, type, paramètres) pour les automatisations avancées. | S |
| EF-54 | Déclencheurs d'appareil (device triggers) : sonnette, code valide/invalide, badge, entrée changée. | C |

### 5.6 Diagnostics & journalisation

| ID | Exigence | Prio |
|---|---|---|
| EF-60 | `diagnostics.py` : infos système, capacités, derniers états, avec **identifiants, n° de série et adresses masqués**. | M |
| EF-61 | Logs : `warning` une seule fois à la perte de connexion, `info` au retour (pattern « log when unavailable »). Jamais de mot de passe dans les logs. | M |
| EF-62 | Problèmes remontés via le registre des réparations si l'utilisateur doit agir (ex. API HTTP désactivée, droits manquants). | S |

## 6. Exigences non fonctionnelles

| ID | Exigence |
|---|---|
| ENF-01 | Compatibilité : Home Assistant stable courante et les 2 précédentes (au 5/12/2026 : **≥ 2026.10**) ; Python de la version HA courante. Version minimale déclarée dans `hacs.json`. |
| ENF-02 | 100 % asynchrone ; session HTTP fournie par HA (`async_get_clientsession` / `async_create_clientsession` si SSL non vérifié). |
| ENF-03 | **Client API découplé** de Home Assistant : module `api.py` sans import `homeassistant`, testé seul contre un faux appareil reproduisant le Verso de référence ; publiable plus tard comme bibliothèque PyPI. `py2n` n'est pas retenu (§10.1). |
| ENF-04 | Exceptions typées (`TwoNConnectionError`, `TwoNAuthError`, `TwoNPermissionError`, `TwoNNotSupportedError`, `TwoNApiError(code)`, `TwoNInvalidResponseError`), converties en `ConfigEntryNotReady` / `ConfigEntryAuthFailed` / `HomeAssistantError`. Pas de `except Exception` hors points de frontière documentés. |
| ENF-05 | Typage complet (`mypy --strict` sur le client, `mypy` sur l'intégration), lint/format `ruff`. |
| ENF-06 | Tests `pytest-homeassistant-custom-component` : config flow (tous chemins, y compris reauth/reconfigure), setup/unload, chaque plateforme, actions, écouteur d'événements, diagnostics (snapshot). Couverture ≥ 90 %. Fixtures JSON réelles par endpoint. |
| ENF-07 | CI GitHub Actions : `hassfest`, validation HACS, ruff, mypy, pytest sur chaque PR. |
| ENF-08 | Charge réseau : 1 requête groupée de statut par intervalle + 1 long-poll ; aucune requête depuis les propriétés d'entité. Timeout requête 10 s. |
| ENF-09 | Sécurité : HTTPS par défaut, avertissement si HTTP ; aucun secret journalisé ni exposé dans les attributs ; codes PIN jamais publiés. |
| ENF-10 | Traductions FR et EN complètes (config, options, erreurs, entités, actions, exceptions). |
| ENF-11 | Documentation : README (installation, prérequis 2N — compte API et droits par service —, entités, actions, exemples d'automatisations testés), CHANGELOG, LICENSE MIT, **guide de migration v1 → v2** (correspondance des entités et actions, réécriture des automatisations). |
| ENF-12 | Versionnage sémantique ; releases GitHub publiées via HACS. |

## 7. Architecture cible

```
custom_components/two_n/
├── __init__.py          # async_setup (actions), async_setup_entry / unload, runtime_data
├── const.py             # DOMAIN, clés de config, valeurs par défaut
├── api.py               # client 2N : transport, auth Basic/Digest, erreurs typées
├── coordinator.py       # DataUpdateCoordinator (statuts périodiques)
├── events.py            # TwoNEventListener (log/subscribe + log/pull, backoff)
├── entity.py            # TwoNEntity de base (device_info, unique_id, disponibilité)
├── config_flow.py       # user / reauth / reconfigure / options
├── services.py          # enregistrement des actions
├── diagnostics.py
├── binary_sensor.py  button.py  camera.py  event.py  sensor.py  switch.py  (lock.py ?)
├── manifest.json  services.yaml  icons.json  strings.json
└── translations/ en.json  fr.json
tests/
├── fixtures/            # réponses JSON réelles par endpoint et par modèle
└── test_*.py
```

Données d'exécution : `entry.runtime_data = TwoNData(client: TwoNClient, coordinator, listener)`.
Identifiants uniques d'entité : `{serial}_{type}_{index_ou_nom}`.

### 5.7 Entités livrées (L3) sur le Verso de référence

| Entité | Clé | Remarque |
|---|---|---|
| `button` Ouvrir (commutateur 1, 2) | `switch_N_open` | Switches activés et monostables |
| `button` Redémarrer | `restart` | Catégorie configuration |
| `binary_sensor` Commutateur N actif | `switch_N_active` | Tous les switches activés |
| `binary_sensor` Entrée `input1`, `Wiegand.input1` | `io_<port>` | **Désactivées par défaut, activées automatiquement à la première activité** : entrée active à la mise en place de l'intégration, ou changement d'état vu par événement ou interrogation. Une entité désactivée par l'utilisateur n'est jamais réactivée. |
| `binary_sensor` Sabotage `Wiegand.tamper` | `io_Wiegand.tamper` | Classe `tamper`, diagnostic. Désactivée par défaut ; activée seulement sur un **changement** d'état (1 au repos ne suffit pas). **À vérifier** : le Verso renvoie `state: 1` au repos dans la capture ; si 1 signifie « fermé », l'état devra être inversé. |
| `switch` Sortie `relay1`, `output1`, `led_secured`, `Wiegand.output1` | `io_<port>` | **Désactivées par défaut** : piloter une sortie à la main contourne la logique des switches 2N |
| `switch` Commutateur N | `switch_N` | Switches bistables seulement (aucun sur le Verso de référence) |
| `sensor` Appel | `call_state` | Enum : `idle`, `connecting`, `ringing`, `connected`, `other` ; attributs `direction`, `session` (jamais le correspondant) |
| `sensor` Compte SIP N | `sip_N` | Comptes avec enregistrement activé ; désactivé par défaut si le compte l'est |
| `sensor` Dernier démarrage | `boot_time` | Horodatage, diagnostic, stable malgré la dérive d'horloge |
| `camera` | `camera` | Instantané à la résolution supportée la plus proche (640×480 par défaut) ; flux `rtsp://…:554/h264_stream` si l'option RTSP est active |

Les commandes en échec lèvent une erreur traduite (`command_failed`) et déclenchent un rafraîchissement.

### 5.8 Événements temps réel livrés (L4)

- Abonnement `log/subscribe` (durée 90 s) puis long-polling `log/pull` (30 s) dans une tâche de fond ; reconnexion avec délai croissant 2 s → 5 min ; un seul avertissement par panne et un message au retour, suivi d'une relecture complète de l'état ; ré-abonnement silencieux si le canal est perdu (redémarrage de l'appareil) ; ré-authentification si les identifiants sont refusés ; arrêt avec avertissement si le compte n'a pas le droit au journal ; désabonnement au déchargement.
- Mise à jour immédiate des entités : `InputChanged`, `OutputChanged`, `SwitchStateChanged`, `CallStateChanged` ; `RegistrationStateChanged` déclenche une relecture.
- Entités : `event` **Sonnette** (`ring`, attribut `button`) sur `KeyPressed` d'un bouton d'appel (`%N`) ; `event` **Accès** (code / badge / empreinte / clé mobile valide ou invalide, utilisateur authentifié ou refusé) ; `binary_sensor` **Mouvement** (`MotionDetected` `in`/`out`), désactivé par défaut et activé automatiquement au premier mouvement détecté. Créées seulement si l'option est active et que l'appareil annonce ces événements.
- Bus : `two_n_event` (`device_id`, `event`, `params`, `utc_time`) pour tous les événements.
- **Confidentialité** : le paramètre `code` n'est jamais publié ; les chiffres du clavier (`KeyPressed`/`KeyReleased` hors `%N`) sont remplacés par `#` ; `DtmfEntered` n'est jamais publié (le recorder de Home Assistant enregistre les événements du bus).
- **À confirmer sur l'appareil** (`scripts/capture_events.py`) : noms et valeurs des paramètres, notamment `key` des boutons d'appel, `valid` des codes et badges, `state` de `MotionDetected`, états de `CallStateChanged` et nom de l'utilisateur dans `UserAuthenticated`.

## 8. Plan de livraison

| Lot | Contenu | Critère de sortie |
|---|---|---|
| **L0** ✅ | Socle : nettoyage du dépôt, LICENSE, CI (hassfest, HACS, ruff, mypy, pytest), squelette des fichiers. | CI verte sur un squelette vide. |
| **L1** ✅ | Client `api.py`, fixtures JSON capturées sur le Verso de référence, faux appareil de test, tests. | Toutes les requêtes du §5 validées sur le Verso 2.50.2.76.6 (Basic et Digest, HTTP et HTTPS). |
| **L2** ✅ | Config flow complet (user, reauth, reconfigure, options), setup/unload, appareil, diagnostics. | Tests du flow 100 % ; ajout/suppression/reconfiguration OK en réel. |
| **L3** ✅ | Plateformes polling : switches/porte, entrées/sorties IO, caméra, capteurs diagnostic, bouton redémarrer. | Entités conformes au §5.3 sur appareil réel. |
| **L4** ✅ | Écouteur d'événements temps réel, `event` sonnette/accès, état d'appel, bus HA. | Sonnerie visible dans HA en < 1 s ; reconnexion après coupure réseau. |
| **L5** | Actions, traductions finales, README/exemples, guide de migration v1 → v2, CHANGELOG, release **v2.0.0**. | Checklist Quality Scale Silver cochée. |
| L6+ | Éléments « C » (affichage image, device triggers, découverte…). | — |

## 9. Critères d'acceptation globaux

1. Installation via HACS et ajout via l'UI sans aucune erreur dans les logs.
2. Aucune entité « fantôme » : toute entité créée correspond à une capacité réelle et a un état valide.
3. Ouverture de porte depuis HA en < 1 s ; sonnerie détectée en < 1 s.
4. Perte réseau de l'appareil → entités `unavailable`, un seul warning ; retour automatique sans redémarrer HA.
5. Changement de mot de passe sur l'appareil → notification de reauth.
6. Déchargement / rechargement de l'entrée sans fuite de tâche ni abonnement orphelin côté 2N.
7. CI verte ; `hassfest` et validation HACS sans erreur.

## 10. Décisions

| # | Sujet | Décision (5/12/2026) |
|---|---|---|
| Q1 | **Domaine** | Nouveau domaine **`two_n`** (au plus près de la marque « 2N » ; un domaine ne peut pas commencer par un chiffre). Nom affiché : « 2N ». Vérifié libre dans Home Assistant core 2026.12. |
| Q2 | **Compatibilité v1** | Rupture assumée : pas de migration automatique des entités. Un **guide de migration** décrit la correspondance des entités et actions pour corriger les automatisations. L'ancien dossier `twon_intercom` est supprimé ; l'utilisateur retire l'ancienne intégration puis ajoute la nouvelle. |
| Q3 | **Gâche** | `button` « Ouvrir » (action `trigger`) pour les switches monostables ; `switch` pour les bistables. L'entité `lock` est reportée : le Verso de référence ne renvoie que `type: normal` et aucun moyen fiable de reconnaître une serrure n'a été observé. |
| Q4 | **Bibliothèque** | Retenue initialement : `py2n` 0.6.0. **Révisé en L1** après essais sur le Verso : client maison `api.py` (voir §10.1). |
| Q5 | **Matériel de test** | 2N IP Verso, firmware **2.50.2.76.6**. |
| Q6 | **Langue** | Code, commentaires et docstrings en anglais ; documentation utilisateur FR + EN. |
| Q7 | **Version HA minimale** | 2026.10 (stable courante 2026.12 − 2). |

### 10.1 Évaluation de `py2n` 0.6.0 et choix d'un client maison (L1)

Constats faits avec les réponses réelles du Verso 2.50.2.76.6 :

| Constat | Conséquence |
|---|---|
| Le Verso renvoie **deux** en-têtes `WWW-Authenticate` sur un 401, **Basic en premier**, puis Digest. `aiohttp.DigestAuthMiddleware` (utilisé par `py2n`) ne lit que le premier. | Le Digest de `py2n` ne s'authentifie jamais sur cet appareil. |
| Le realm Digest change selon le groupe de droits de l'endpoint (`HTTP API (1/00000001)`, `(2/00000100)`…). | Il faut rejouer la requête à chaque changement de realm. |
| `api_request()` de `py2n` lit `result["switches"]` quand une réponse n'a pas de `result` (cas des commandes, qui répondent `{"success": true}`). | `KeyError` sur les actions. |
| `api_request()` exige une réponse JSON. | Impossible de récupérer l'image de la caméra. |
| Pas de port explicite, pas de `call/*`, pas d'action `trigger`/`lock`, code non typé, peu testé. | Beaucoup de contournements. |

Décision : **client maison** `api.py` (≈ 450 lignes, typé strict, 97 % de couverture),
avec sa propre prise en charge du Digest (tous les en-têtes, realm par groupe, MD5 `qop=auth`).
Le défaut d'aiohttp pourra être signalé en amont.

### 10.2 Comportement observé sur le Verso de référence

- `/api/system/info` est **public** (200 même avec un mauvais mot de passe) : la validation des identifiants se fait sur `/api/system/status`.
- Sans identifiants ou avec un mauvais mot de passe : HTTP 401, corps `{"success": false, "error": {"code": 9}}`.
- Erreurs applicatives possibles avec HTTP 200 (`/api/audio/caps` → code 2).
- HTTPS (certificat auto-signé) et HTTP actifs ; Basic et Digest acceptés.
- **Client `api.py` validé sur l'appareil le 5/12/2026** (`scripts/probe_device.py`, lecture seule) : 14/14 vérifications OK en **HTTPS + Digest** et en **HTTPS + Basic** (identifiants, mauvais mot de passe → code 9, erreur en HTTP 200 → code 2, JPEG de 19,7 Ko). HTTP non testé, à la demande de l'utilisateur : il reste proposé mais signalé comme non validé.
- Switches 1 et 2 actifs, monostables ; ports `relay1`, `output1`, `led_secured`, `Wiegand.output1` (sorties), `input1`, `Wiegand.input1`, `Wiegand.tamper` (entrées) ; aucun écran ; 52 types d'événements.

## Annexe A — Endpoints API 2N utilisés

| Endpoint | Méthode | Usage |
|---|---|---|
| `/api/system/info` | GET | Modèle, n° de série, versions, nom |
| `/api/system/status` | GET | `upTime`, heure système |
| `/api/system/restart` | POST | Redémarrage |
| `/api/switch/caps` · `status` · `ctrl` | GET / POST | Gâches et relais logiques |
| `/api/io/caps` · `status` · `ctrl` | GET / POST | Entrées / sorties physiques |
| `/api/camera/caps` · `snapshot` | GET | Résolutions, instantané JPEG |
| `/api/call/status` · `dial` · `answer` · `hangup` | GET / POST | Gestion des appels |
| `/api/phone/status` | GET | Comptes SIP |
| `/api/log/caps` · `subscribe` · `pull` · `unsubscribe` | GET / POST | Événements temps réel |
| `/api/display/caps` · `image` | GET / PUT / DELETE | Écran (lot ultérieur) |
| `rtsp://<hôte>:554/h264_stream` | RTSP | Flux vidéo (service RTSP à activer sur l'appareil) |

> Les noms exacts des champs et événements sont à confirmer sur la documentation
> officielle du firmware 2.50 et par captures réelles sur le Verso de référence (fixtures) en L1.
