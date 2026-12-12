<p align="center">
  <img src="logo/motioneye-logo.png" width="96" height="96" alt="motionEye Modern">
</p>

<h1 align="center">motionEye Modern</h1>

<p align="center">
  Fork modernisé de <a href="https://github.com/motioneye-project/motioneye">motionEye</a> conçu pour <strong>Docker / Unraid</strong> : interface NVR professionnelle sombre &amp; claire, réorganisation persistante des caméras et streaming <strong>go2rtc (WebRTC + Proxy HTTP/MP4)</strong> — tout en conservant 100 % des fonctionnalités natives de motionEye.
</p>

---

## Nouveautés et améliorations de ce fork

### Interface NVR professionnelle (Sombre & Clair)
- **Design sobre et structuré** : palette graphite/carbone en mode sombre (par défaut) et gris technique en mode clair, avec sélecteur de thème instantané dans la barre supérieure (sans flash au chargement).
- **Ergonomie épurée** : coins nets, contrôles industriels (boutons, interrupteurs, sliders de précision), tiroir de paramètres réorganisé, suppression du pied de page pour maximiser la surface d'affichage des caméras.
- **Identité visuelle vidéosurveillance** : icône CCTV vectorielle (en-tête, favicon, PWA et icône Docker Unraid).
- **Invalidation automatique du cache navigateur** : les assets CSS/JS/SVG utilisent un hash dynamique afin d'éviter les problèmes de cache lors des mises à jour Docker.

### Réorganisation des caméras (persistante côté serveur)
- Bouton dédié dans la barre supérieure ouvrant un **mode réorganisation** clair.
- **Glisser-déposer** direct sur la grille ou **flèches avant / après** avec indicateur de position (`#1`, `#2`...) et bouton *Réinitialiser*.
- **Sauvegarde côté serveur** dans `motion.conf` (`@camera_order`) via `POST /config/reorder/` : tous vos appareils partagent le même ordre, et celui-ci est inclus automatiquement dans les sauvegardes/restaurations motionEye.

### Support go2rtc — WebRTC & Proxy HTTP/MP4 sécurisé
- **Configuration centralisée** : URL de votre serveur `go2rtc` dans *Paramètres généraux* avec bouton **Tester go2rtc** et sélecteur de flux automatique (**Choisir un flux go2rtc**) sur chaque caméra.
- **Signalisation WebRTC relayée par motionEye** (`POST /webrtc/{id}/offer/`) : aucun problème CORS ou HTTPS/mixed-content, et respect de l'authentification motionEye (`admin-only` inclus).
- **Exposition sur Internet sans exposer go2rtc** : proxy vidéo HTTP/MP4 intégré (`GET /webrtc/{id}/stream/`) qui relaie le flux H.264 + audio via le seul port web de motionEye (et votre reverse proxy HTTPS), sans ouvrir les ports `1984` ni `8555` de go2rtc.
- **Cascade automatique à 3 niveaux** (configurable via *Mode go2rtc*) :
  1. **WebRTC** en local (latence ~0,2 s),
  2. **go2rtc Proxy (HTTP/MP4)** si WebRTC est bloqué (accès distant derrière un reverse proxy),
  3. **MJPEG natif** si go2rtc est indisponible, avec reconnexion automatique en arrière-plan.
- **Contrôle audio** (bouton son/muet sur chaque caméra dotée d'une piste audio) et arrêt du polling MJPEG redondant lorsque go2rtc est actif.

### Journal d'accès & connexion Observateur (Admin uniquement)
- **Suivi persistant** de chaque connexion (*Connexion* / *Échec*) ET de chaque ouverture du site (*Accès*) par un utilisateur *Observateur* déjà connecté, enregistré dans `/etc/motioneye/observer_access.jsonl` (conservé après redémarrage/mise à jour Docker).
- **Informations collectées** : date, heure, type d'événement (`Connexion` / `Accès` / `Échec`), nom d'utilisateur, adresse IP réelle (avec prise en charge des reverse proxies `X-Forwarded-For` / `X-Real-IP` / `CF-Connecting-IP`), résumé navigateur/OS, langue et `User-Agent` complet.
- **Strictement réservé à l'administrateur** : accessible en un clic depuis l'icône horloge dans l'en-tête ou via *Paramètres généraux → Journal Observateur* (filtres Tous / Connexions / Accès / Échecs, actualisation et suppression ; bloqué en `403` pour l'observateur).

### Valeurs par défaut optimisées à l'ajout d'une caméra
- **Détection de mouvement désactivée par défaut** (`@motion_detection off` / `pause on`) lors de l'ajout d'une nouvelle caméra (vos caméras déjà configurées ne sont pas modifiées).
- **Fréquence d'images par défaut à 15 fps** (`framerate = 15`, `stream_maxrate = 15`) au lieu de 2 fps.

---

## Déploiement rapide (Docker / Unraid)

L'image Docker multi-architecture (`linux/amd64`, `linux/arm64`) est compilée et publiée automatiquement sur **GitHub Container Registry** à chaque push :

```text
ghcr.io/thelifeisagame/motioneye-modern:latest
```

### Docker Compose

```yaml
services:
  motioneye:
    image: ghcr.io/thelifeisagame/motioneye-modern:latest
    container_name: motioneye-modern
    restart: unless-stopped
    environment:
      - TZ=Europe/Paris
    ports:
      - "8765:8765"
    volumes:
      - /etc/localtime:/etc/localtime:ro
      - /mnt/user/appdata/motioneye-modern/config:/etc/motioneye
      - /mnt/user/appdata/motioneye-modern/media:/var/lib/motioneye
```

### Unraid

Un template XML prêt à l'emploi ([`unraid/motioneye-modern.xml`](unraid/motioneye-modern.xml)) ainsi qu'un guide complet étape par étape (installation Unraid, reverse proxy HTTPS, configuration go2rtc) sont disponibles dans **[`UNRAID.md`](UNRAID.md)**.

---

## Configuration de go2rtc en 30 secondes

1. Ouvrez **Paramètres** → **Paramètres généraux**.
2. Renseignez **go2rtc URL** (ex. `http://192.168.1.10:1984` ou `http://go2rtc:1984`).
3. Choisissez **Mode go2rtc** :
   - **Auto** : WebRTC en local, bascule automatique sur le Proxy HTTP/MP4 à distance.
   - **Proxy motionEye** : passe toujours par le proxy HTTP/MP4 intégré (recommandé derrière un reverse proxy Web sans exposer go2rtc).
   - **WebRTC direct uniquement** : WebRTC uniquement puis fallback MJPEG.
4. Cliquez sur **Tester go2rtc**, puis **Appliquer**.
5. Sur chaque caméra, ouvrez la section **WebRTC (go2rtc)**, activez l'interrupteur, cliquez sur **Choisir un flux go2rtc**, puis **Appliquer**.

---

## Compatibilité & Crédits

Ce dépôt est basé sur le projet open-source **[motioneye-project/motioneye](https://github.com/motioneye-project/motioneye)** et distribué sous licence **GPL-3.0-or-later** ([`LICENSE`](LICENSE)).
Les configurations existantes (`/etc/motioneye`) restent 100 % compatibles avec motionEye officiel.
