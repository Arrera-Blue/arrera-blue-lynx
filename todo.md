# TODO — `arrera-blue-lynx` : Correctif CachyOS sur `x86_64` (Priorité GRUB `7.3.6-200` vs `7.3.6-3.cachyos1`) & Désactivation CachyOS sur ARM64 (`aarch64`)

Ce document détaille les modifications à apporter dans `arrera-blue-lynx` pour corriger :
1. **Sur `x86_64`** : le fait que le système redémarre sur le noyau Fedora mis à jour (`7.3.6-200.fc44`) au lieu du noyau CachyOS (`7.3.6-3.cachyos1.fc44`), ce qui empêche ensuite `arrera-cleanup-fedora-kernel.service` de supprimer le noyau Fedora.
2. **Sur `aarch64` (ARM64)** : l'erreur ligne 35 lors de la sélection de CachyOS (le dépôt Copr `bieszczaders/kernel-cachyos` n'existant que pour `x86_64`).

---

## 1. Analyse des deux problèmes

### A. Pourquoi `x86_64` a démarré sur `7.3.6-200.fc44` au lieu de `7.3.6-3.cachyos1.fc44`
1. Pendant l'OOBE, l'étape `abpm update -y --progress` met d'abord à jour le noyau Fedora (`6.19.10-300.fc44` -> `7.3.6-200.fc44`).
2. Ensuite, `abpm install --dnf --progress kernel-cachyos` installe `7.3.6-3.cachyos1.fc44`.
3. Lors du tri des versions par GRUB2 (`blscfg` et `10_linux`), `7.3.6-200.fc44` est classé **plus récent** que `7.3.6-3.cachyos1.fc44` car le numéro de release **`200` > `3`** ! Le noyau Fedora `7.3.6-200.fc44` prend donc l'**index `0`**.
4. De plus, `/etc/default/grub` contient `GRUB_DEFAULT=0` (et `/boot/efi/EFI/fedora/grubenv` contient `saved_entry=0`), si bien que GRUB démarre toujours l'index `0` (`7.3.6-200.fc44`) en ignorant `grubby --set-default`.
5. Au redémarrage, comme `uname -r` vaut `7.3.6-200.fc44.x86_64` (et non `*cachyos*`), le service `arrera-cleanup-fedora-kernel.service` s'arrête immédiatement (`Noyau actif != cachyos, nettoyage ignoré`) et ne désinstalle pas le noyau Fedora.

### B. Pourquoi `aarch64` (ARM64) échoue à la ligne 35
- Le dépôt Copr `bieszczaders/kernel-cachyos` renvoie `HTTP 200` sur `fedora-44-x86_64` mais **`HTTP 404`** sur `fedora-44-aarch64` (aucun build ARM64 n'existe pour CachyOS).

---

## 2. Modifications à effectuer dans `arrera-blue-lynx`

### [ ] A. Garantir l'amorçage sur CachyOS au redémarrage sur `x86_64` (`arrera_blue_lynx/core/installer.py`)
- **Fichier** : [arrera_blue_lynx/core/installer.py](file:///Users/baptistep/Documents/arrera-blue/arrera-blue-lynx/arrera_blue_lynx/core/installer.py) (fonctions `_build_cachyos_commands()` et `_CLEANUP_SCRIPT_CONTENT`)
- **Actions dans `_build_cachyos_commands()`** (après installation de `kernel-cachyos` et vérification que `/boot/vmlinuz-${CACHYOS_KVER}` et `/boot/initramfs-${CACHYOS_KVER}.img` sont bien présents) :
  1. **Purger les entrées BLS et images `/boot` des noyaux Fedora avant le reboot** :
     - Dès lors que `/boot/vmlinuz-${CACHYOS_KVER}` et `/boot/initramfs-${CACHYOS_KVER}.img` existent, supprimer de `/boot/loader/entries/*.conf` et de `/boot/{vmlinuz,initramfs}-*` toutes les entrées qui ne sont ni `*cachyos*` ni `*rescue*` :
       ```bash
       if [ -f "/boot/vmlinuz-${CACHYOS_KVER}" ] && [ -f "/boot/initramfs-${CACHYOS_KVER}.img" ]; then
         for bls in /boot/loader/entries/*.conf; do
           [ -f "$bls" ] || continue
           case "$(basename "$bls")" in
             *cachyos*|*rescue*) ;;
             *) rm -f "$bls" ;;
           esac
         done
         for kfile in /boot/vmlinuz-* /boot/initramfs-*.img; do
           [ -e "$kfile" ] || continue
           case "$(basename "$kfile")" in
             *cachyos*|*rescue*) ;;
             *) rm -f "$kfile" ;;
           esac
         done
       fi
       ```
     - Ainsi, `7.3.6-200.fc44` ne peut plus jamais passer devant `7.3.6-3.cachyos1.fc44` à l'index `0` de GRUB (en UEFI BLS comme en BIOS Legacy `grub2-mkconfig`).
  2. **Configurer `GRUB_DEFAULT=saved`, `grubby --set-default` et synchroniser `grubenv`** :
     - Remplacer `GRUB_DEFAULT=0` par `GRUB_DEFAULT=saved` dans `/etc/default/grub`.
     - Appeler `grubby --set-default="/boot/vmlinuz-${CACHYOS_KVER}"`.
     - Régénérer `/boot/grub2/grub.cfg` via `grub2-mkconfig -o /boot/grub2/grub.cfg` (et remettre `set timeout=0` / `set timeout_style=hidden`).
     - Copier `/boot/grub2/grubenv` vers `/boot/efi/EFI/fedora/grubenv` si `/boot/efi/EFI/fedora` existe.
- **Actions dans `_CLEANUP_SCRIPT_CONTENT`** (exécuté au redémarrage sur CachyOS par `arrera-cleanup-fedora-kernel.service`) :
  1. Après `abpm remove --dnf -y "${FEDORA_PKGS[@]}"`, ajouter un fallback `rpm -e --nodeps "${FEDORA_PKGS[@]}" 2>/dev/null || true` si jamais un sous-paquet Fedora résiduel bloquait encore, puis nettoyer tout fichier `/boot/*fc*` non-cachyos / non-rescue restant.

### [ ] B. Sauter automatiquement la page `HomeKernelPage` sur ARM64 (`arrera_blue_lynx/pages/home/kernel.py`)
- **Fichier** : [arrera_blue_lynx/pages/home/kernel.py](file:///Users/baptistep/Documents/arrera-blue/arrera-blue-lynx/arrera_blue_lynx/pages/home/kernel.py)
- **Actions** :
  1. Importer `platform` et ajouter :
     ```python
     def is_cachyos_supported_arch() -> bool:
         return platform.machine().lower() in ("x86_64", "amd64")
     ```
  2. Ajouter la méthode `should_skip(self) -> bool` dans `HomeKernelPage` :
     ```python
     def should_skip(self) -> bool:
         """Saute le choix du noyau sur les architectures non supportées par CachyOS (ex: aarch64)."""
         if not is_cachyos_supported_arch():
             self._state.kernel = "fedora"
             print(f"[HomeKernelPage] Architecture {platform.machine()} détectée -> noyau Fedora conservé (CachyOS x86_64 uniquement)")
             return True
         return False
     ```
  3. Dans `_build_user_commands()` ([arrera_blue_lynx/core/installer.py](file:///Users/baptistep/Documents/arrera-blue/arrera-blue-lynx/arrera_blue_lynx/core/installer.py#L147-L157)), rendre `useradd` idempotent (`if ! id -u <user> >/dev/null 2>&1; then useradd ...; fi`).

### [ ] C. Redémarrage automatique de l'OS au clic sur « Commencer » (`arrera_blue_lynx/pages/common/finish.py`)
- **Fichier** : [arrera_blue_lynx/pages/common/finish.py](file:///Users/baptistep/Documents/arrera-blue/arrera-blue-lynx/arrera_blue_lynx/pages/common/finish.py)
- **Actions** :
  1. Sur les éditions graphiques (`Home`, `Education`, `Enterprise`), lorsque l'utilisateur clique sur le bouton **« Commencer »** de la page finale (`FinishPage`) :
     - Si l'application tourne en mode réel (`not demo_mode` / `os.geteuid() == 0`), planifier un redémarrage différé d'1 à 2 secondes en arrière-plan (`subprocess.Popen(["bash", "-c", "sleep 2 && (systemctl reboot || reboot)"])`) juste avant de fermer la fenêtre (`on_finish()`).
     - Ce délai de 2 secondes laisse `arrera-oobe.sh` désactiver proprement `arrera-oobe.service` et activer `gdm.service` + `graphical.target`, tout en garantissant que la machine redémarre systématiquement (même si `arrera-oobe.sh` sur l'ISO est une version antérieure).

### [ ] D. Packaging RPM (`arrera-blue-lynx.spec`)
- **Fichier** : [arrera-blue-lynx.spec](file:///Users/baptistep/Documents/arrera-blue/arrera-blue-lynx/arrera-blue-lynx.spec)
- **Actions** :
  1. Incrémenter `Release` à `4%{?dist}` (`2026.1.0-4`).
  2. Mettre à jour le `%changelog` et builder sur le Copr `arrera-software/arrera-blue`.


---

# Relecture complète du 14/12/2026

> **Note :** toute la partie CachyOS ci-dessus est périmée, CachyOS a été retiré en version -6. Elle peut être supprimée, ainsi que `assets/kernels/` et les passages du README.

🔴 grave · 🟠 important · 🟡 qualité. **[testé]** = reproduit, **[lu]** = vu dans le code seulement.

## 🔴 Bloquant
- [ ] **Mots de passe en clair dans le journal** [affichage testé, envoi au journal déduit du service]
  - **Où :** `core/window.py:99` : `print(f"... {self.state}")`
  - **Problème :** l'affichage contient le mot de passe de l'utilisateur et celui de root. `arrera-oobe.service` envoie la sortie au journal.
  - **Correctif :** supprimer ce `print`, et déclarer `password` et `root_password` avec `field(repr=False)` (`core/state.py:86, 102`).
  - [ ] Machines déjà installées : purger l'ancien journal et conseiller de changer les mots de passe.
- [ ] **Identifiant `arrera` accepté, mais l'assistant recommence ensuite sans fin** [acceptation testée, boucle lue]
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
