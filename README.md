# Picnic-Rezepte für Home Assistant

Kleine private Erweiterung: liest Rezepte, die in der Picnic-App mit dem Herz markiert sind,
legt sie in Mealie an und kann ihre Zutaten in den Picnic-Warenkorb legen. Bestellt wird nie.

Voraussetzung: Die Integrationen **Picnic** und **Mealie** sind in Home Assistant eingerichtet.
Die Erweiterung nutzt deren Anmeldung und speichert selbst keine Zugangsdaten.

Der Zugriff auf Picnic-Rezepte ist inoffiziell und kann nach Änderungen bei Picnic ausfallen.
Keine Verbindung zu Picnic oder Mealie. Von Claude geschrieben.

Der Aufbau der Picnic-Seiten ist der Bibliothek [picnic-api](https://www.npmjs.com/package/picnic-api) (MIT) entnommen.

| Aktion | Zweck |
| --- | --- |
| `picnic_rezepte.liste` | Rezepte mit Herz anzeigen |
| `picnic_rezepte.rezept` | Ein Rezept mit Zutaten und Schritten lesen |
| `picnic_rezepte.uebertragen` | Ein Rezept in Mealie anlegen oder mit einem vorhandenen verknüpfen. Mit `aktualisieren: true` wird ein schon übertragenes Rezept neu geschrieben |
| `picnic_rezepte.in_warenkorb` | Zutaten eines Rezepts in den Warenkorb legen |
| `picnic_rezepte.aus_warenkorb` | Rezept wieder aus dem Warenkorb nehmen |
| `picnic_rezepte.seite` | Rohdaten einer Picnic-Seite, nur zur Fehlersuche |

Optional: Ein Zahlen-Helfer `input_number.picnic_portionen` legt fest, für wie viele Portionen Rezepte übertragen und eingekauft werden. Ohne ihn gelten beim Übertragen die Portionen des Originals und beim Einkaufen die Haushaltsgröße aus dem Picnic-Konto.
