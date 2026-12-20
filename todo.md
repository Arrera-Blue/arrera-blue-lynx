# TODO : `arrera-blue-lynx`

Relecture du 14/12/2026, mise à jour le 20/12/2026.

🔴 grave · 🟠 important · 🟡 qualité. **[testé]** = reproduit, **[lu]** = vu dans le code seulement.

## 🔴 Bloquant
- [x] **Mots de passe en clair dans le journal** (corrigé le 20/12/2026, version -10) [affichage testé, envoi au journal déduit du service]
  - **Où :** `core/window.py:99` : `print(f"... {self.state}")`
  - **Problème :** l'affichage contient le mot de passe de l'utilisateur et celui de root. `arrera-oobe.service` envoie la sortie au journal.
  - **Correctif :** supprimer ce `print`, et déclarer `password` et `root_password` avec `field(repr=False)` (`core/state.py:86, 102`).
  - [ ] Machines déjà installées : purger l'ancien journal et conseiller de changer les mots de passe.
- [x] **Identifiant `arrera` accepté, mais l'assistant recommence ensuite sans fin** (réservé depuis la version -10 ; les noms existants sur le système sont aussi refusés) [acceptation testée, boucle lue]
  - `arrera-installer/kiosk/arrera-oobe.sh:150` ignore cet utilisateur. L'ajouter à `RESERVED_USERNAMES` (`core/state.py:9`), avec les comptes système (`gdm`, `adm`, `mail`...). Mieux : refuser tout nom existant dans `/etc/passwd` ou `/etc/group`.
- [x] **Page Wi-Fi sans issue** (bouton « Ignorer cette étape » ajouté le 20/12/2026, sauf sur Education où Internet est obligatoire ; reste à vérifier en VM) [lu] : `pages/common/wifi.py:209, 283`. « Suivant » reste grisé sans connexion, et le bouton « Ignorer » annoncé ligne 184 n'existe pas. Une machine sans réseau est bloquée. Ajouter « Continuer sans Internet » et passer la page s'il n'y a pas de carte Wi-Fi.
- [x] **Installation bloquée hors ligne** (corrigé le 20/12/2026 : un échec de logiciel n'arrête plus l'assistant sur Home ; sur Education il affiche une erreur et « Réessayer » ; reste à vérifier en VM et à proposer ces logiciels plus tard) [lu] : `core/installer.py:146, 283` (l'édition Server n'est pas concernée, ses appels à `abpm` tolèrent l'échec). Avec `set -euo pipefail`, un échec d'`abpm` arrête tout. Séparer l'essentiel (compte, langue, clavier) des logiciels, qui doivent pouvoir échouer et être proposés plus tard.
- [ ] **Aucune sortie après une erreur** [lu] : `pages/common/install.py`. « Réessayer » ajouté le 20/12/2026, ainsi que la liste des applications manquantes avec « Continuer sans ces applications ». Reste « Continuer » après une erreur bloquante et « Voir le journal ».
- [ ] **Relance impossible** [lu] : après un échec, le compte existe déjà et il est refusé. Rendre la création reprenable (`usermod` si le compte vient de l'assistant).

## 🟠 Important
- [ ] **Âge des enfants demandé mais jamais appliqué** (édition Éducation), alors qu'une diapositive promet des espaces encadrés. Brancher `malcontent`, ou retirer la question et la promesse. `gnome-control-center` Arrera est compilé avec `-Dmalcontent=false` : à réactiver aussi.
- [ ] Mot de passe de 4 caractères minimum, même pour root (`core/state.py:62`). Passer à 8, et utiliser `pwquality` sur Enterprise et Server.
- [ ] Mots de passe écrits dans un script temporaire dans `/tmp`. Les envoyer à `chpasswd` par l'entrée standard. Le mot de passe Wi-Fi est visible dans les arguments de `nmcli` (`core/network.py:157`).
- [ ] L'interface reste en français quelle que soit la langue choisie. Ajouter gettext.

## 🟡 Qualité
- [ ] Supprimer les restes de CachyOS, retiré en version -6 : `assets/kernels/` et les passages du README.
- [ ] Passer GTK4, libadwaita et cage de `Recommends` à `Requires` pour les éditions graphiques.
- [ ] `agent.md` décrit du C++ alors que le projet est en Python. README à mettre à jour.
- [ ] Ajouter une licence et des tests : `state.py` et la génération des scripts se testent sans interface.

## 🆕 Fonctionnalité : choisir le type de serveur (édition Server)

**But :** une seule ISO Server. Au premier démarrage, l'assistant demande quel serveur installer : **Entreprise**, **Home** ou **Éducation**.

**Où :** `arrera_blue_lynx/editions/main_server.py` et `arrera_blue_lynx/core/state.py`

### 1. Question dans l'assistant
- [ ] `core/state.py` : ajouter `server_role: str = "minimal"` à `SetupState`.
- [ ] `main_server.py` : ajouter `_select_server_role(state)`, sur le modèle de `_select_locale_and_keymap`, appelée dans `main()` après `_configure_network`. Renuméroter les étapes suivantes.
  ```
  Type de serveur :
    1) Entreprise
    2) Home
    3) Éducation
    4) Minimal (aucun logiciel en plus)
  ```
- [ ] Afficher le type choisi dans `_print_summary`.

### 2. Contenu de chaque type (proposition, à valider)

| Type | Logiciels proposés |
|---|---|
| Entreprise | FreeIPA (comptes et DNS), Samba (partage de fichiers) |
| Home | Samba, Jellyfin (films et musique), Nextcloud (cloud personnel) |
| Éducation | FreeIPA (comptes élèves et professeurs), Samba, Moodle (cours) |
| Minimal | Rien de plus |

Cockpit et Podman sont déjà dans l'ISO pour tous les types.

- [ ] Valider cette liste, puis vérifier que chaque paquet existe sur x86_64 **et** aarch64. Jellyfin, Nextcloud et Moodle peuvent tourner en conteneurs Podman.
- [ ] Décrire les types dans une table `SERVER_ROLES` (paquets, services, ports), pour en ajouter un sans toucher au reste du code.

### 3. Installation
- [ ] `generate_server_install_script()` : après la mise à jour `abpm`, installer les paquets du type choisi, activer les services et ouvrir seulement les ports utiles avec `firewall-cmd --permanent`.
- [ ] Un échec ne doit pas annuler la création des comptes : afficher clairement ce qui n'a pas été installé.
- [ ] Sans Internet : garder le choix et permettre de relancer l'installation plus tard (par exemple `arrera-blue-lynx-server --role home`, qui ne refait que cette partie).
- [ ] Enregistrer le type dans `/etc/arrera-server-role`, seulement si l'installation a réussi.
- [ ] FreeIPA : installer les paquets ne suffit pas, `ipa-server-install` demande un nom de domaine complet et une IP fixe. Le lancer dans une étape guidée à part.

### 4. Vérification
- [ ] Tester les 4 choix avec `--demo`, puis en VM, avec et sans Internet.
- [ ] Mettre à jour le README (section Édition Server).

**Lié :** sortir `freeipa-server` et `freeipa-server-dns` de l'ISO, voir le point 4.4 de `arrera-release/todo.md`.
