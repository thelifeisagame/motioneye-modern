# Déploiement sur GitHub & Unraid (Docker)

Ce fork de **motionEye** inclut :
- Une **interface web modernisée** avec mode **Sombre** et **Clair** (sélecteur dans la barre supérieure).
- La **réorganisation de l'ordre des caméras** par **glisser-déposer** ou **flèches gauche/droite**, **sauvegardée côté serveur** dans `motion.conf` (`@camera_order`) afin que tous vos appareils partagent le même ordre (et inclus automatiquement dans les sauvegardes/restaurations).
- Un workflow **GitHub Actions** prêt à publier automatiquement l'image Docker multi-arch (`amd64` / `arm64`) sur **GitHub Container Registry (GHCR)**.
- Un **template XML Unraid** et un `docker-compose.yml` prêts à l'emploi.

---

## 1. Publier le fork sur votre GitHub

1. Créez un nouveau dépôt vide sur GitHub nommé **`motioneye-modern`** (`https://github.com/thelifeisagame/motioneye-modern`), sans README ni licence.
2. Les remotes Git et le commit local sont déjà configurés (`origin` → votre dépôt, `upstream` → `motioneye-project/motioneye`). Il ne reste qu'à pousser :

```bash
git push -u origin main
```

3. Ouvrez l'onglet **Actions** de votre dépôt GitHub : le workflow **Docker (GHCR)** se lance automatiquement et publie votre image sur :
   ```text
   ghcr.io/thelifeisagame/motioneye-modern:latest
   ```
4. **Important** : rendez le package GHCR public pour qu'Unraid puisse le télécharger sans authentification :
   - Sur GitHub, allez dans votre dépôt → colonne de droite **Packages** → cliquez sur le package → **Package settings** → **Change visibility** → **Public**.

---

## 2. Installer sur Unraid

### Option A — Via l'interface Docker d'Unraid (le plus simple)

1. Dans Unraid, allez dans **Docker** → **Add Container**.
2. Remplissez les champs :
   - **Name** : `motioneye-modern`
   - **Repository** : `ghcr.io/thelifeisagame/motioneye-modern:latest`
   - **Network Type** : `Bridge`
   - **WebUI** : `http://[IP]:[PORT:8765]/`
3. Ajoutez les ports et volumes :
   - **Port** : Container `8765` → Host `8765` (TCP)
   - **Path** : Container `/etc/motioneye` → Host `/mnt/user/appdata/motioneye/config` (Read/Write)
   - **Path** : Container `/var/lib/motioneye` → Host `/mnt/user/appdata/motioneye/media` (Read/Write)
   - **Path** : Container `/etc/localtime` → Host `/etc/localtime` (Read Only)
   - **Variable** : `TZ` = `Europe/Paris`
4. Cliquez sur **Apply**. L'interface est accessible sur `http://<IP_UNRAID>:8765`.
   - Identifiants par défaut de motionEye : utilisateur `admin`, mot de passe vide.

### Option B — Via le template XML Unraid

1. Copiez [`unraid/motioneye-modern.xml`](unraid/motioneye-modern.xml) (déjà pré-configuré pour `ghcr.io/thelifeisagame/motioneye-modern:latest`) sur la clé USB d'Unraid dans :
   ```text
   /boot/config/plugins/dockerMan/templates-user/my-motioneye-modern.xml
   ```
2. Dans Unraid → **Docker** → **Add Container** → choisissez **motionEye-Modern** dans la liste *Select a template*.

### Option C — Via Unraid Compose Manager

Utilisez directement [`docker/docker-compose.yml`](docker/docker-compose.yml) (déjà pré-configuré pour `ghcr.io/thelifeisagame/motioneye-modern:latest`).

---

## 3. Mise à jour future

Chaque `git push` sur `main` reconstruit automatiquement l'image `:latest` sur GHCR.
Dans Unraid, il suffit de cliquer sur **Check for Updates** puis **Apply Update** sur le conteneur.
