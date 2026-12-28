<!--
The opening post of https://forum.hacf.fr/t/75688, as it stood on 2026-12-28.
Update the thread by editing that post, and copy any change here. Nothing here is
posted automatically.
-->

> ### 📍 Nouveautés et support : sur GitHub
>
> Je maintiens cette intégration seul et bénévolement, alors tout est suivi au même endroit : **[signaler un bug ou poser une question](https://github.com/dasimon135/daikin_madoka/issues/new/choose)**.
>
> **Le Marketplace vous propose chaque nouvelle version**, notes comprises. Sinon, flux RSS `https://github.com/dasimon135/daikin_madoka/releases.atom`, ou **Watch → Releases** sur le dépôt.
>
> Ce fil est fermé : pour une question, passez par GitHub. Le [README](https://github.com/dasimon135/daikin_madoka#readme) fait foi et reste à jour — ce message, non.

Salut à tous !

Voici mon intégration pour piloter les thermostats **Daikin Madoka BRC1H** depuis **Home Assistant**, en **Bluetooth**.

Le BRC1H est un thermostat mural Daikin qui ne se pilote normalement que depuis l'appli mobile Daikin, en Bluetooth. Pas de Wi-Fi, pas de cloud exploitable. Ce projet l'amène dans Home Assistant, en local.

**GitHub :** https://github.com/dasimon135/daikin_madoka

## Deux façons de faire

| | Intégration Home Assistant | Composant ESPHome |
|---|---|---|
| Pour qui | la plupart des gens | si vous voulez une carte dédiée au thermostat |
| Matériel en plus | aucun si Home Assistant est à portée Bluetooth, sinon un ESP32 en proxy Bluetooth | un ESP32 |
| Installation | depuis le Marketplace | dans votre configuration ESPHome |

## Ce que vous obtenez

- Mode (chaud, froid, auto, ventilation, déshumidification), consigne et vitesse de ventilation
- Températures intérieure et extérieure, heures de fonctionnement
- Alerte de filtre, avec un bouton pour l'effacer, et luminosité de l'écran
- Consommation électrique, sur les unités qui la donnent (désactivée par défaut)
- Un état de connexion qui dit pourquoi un thermostat est injoignable, et un bouton Reconnecter
- Les unités de ventilation Daikin VAM, ajoutées et testées par un utilisateur

## Installer l'intégration

1. Paramètres → **Marketplace**, cherchez **Daikin Madoka** et installez-la
2. Redémarrez si Home Assistant le demande
3. Un thermostat à portée est découvert tout seul. Sinon : Paramètres → Appareils et services → **Ajouter une intégration** → *Daikin Madoka*

## L'appairage : l'étape où l'on bloque

Le BRC1H ignore sans rien dire toute liaison Bluetooth qui n'a pas été appairée, et le firmware « Bluetooth Proxy » tout prêt **ne sait pas faire cet appairage**. Il faut ajouter quelques lignes à la configuration du proxy et le reflasher :

- **Par un proxy ESPHome :** les lignes à ajouter sont dans les [prérequis](https://github.com/dasimon135/daikin_madoka#requirements), et la configuration complète commentée dans [docs/esphome-proxy.md](https://github.com/dasimon135/daikin_madoka/blob/main/docs/esphome-proxy.md).
- **Par l'adaptateur de la machine Home Assistant :** appairez une fois avec `bluetoothctl`, comme décrit dans la même section.

À la première connexion, le thermostat affiche une demande : acceptez-la en quelques secondes. Chaque proxy a besoin de son propre appairage.

## Utiliser plutôt le composant ESPHome

La configuration, la version à épingler et un exemple complet sont dans le [README ESPHome](https://github.com/dasimon135/daikin_madoka/blob/main/esphome/README.md).

## Bon à savoir

- Seul le **BRC1H européen** est validé. Le BRC1H71 (Amérique du Nord) et le BRC1HHDAK (Altherma 3) sont connus ou signalés comme non pilotables en Bluetooth.
- Le thermostat est lu environ une fois par minute : un changement fait au mur met un moment à apparaître.

## Crédits

- Intégration Home Assistant d'origine : [@mduran80](https://github.com/mduran80) / pymadoka
- Composant ESPHome madoka : [Petapton/esphome](https://github.com/Petapton/esphome)
- Merci à @Quev1n pour ses essais et ses astuces dans ce fil

Si vous avez des Madoka chez vous, essayez et dites-moi ce que ça donne ! 🙂
