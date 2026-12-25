# AXOS som Home Assistant-integration – plan

Mål: installera i HACS, lägg till integrationen, fyll i ett formulär. Ingen AppDaemon, ingen YAML.

## Uppbyggnad

```
custom_components/axos_energy/
  manifest.json, config_flow.py, coordinator.py, sensor.py, switch.py, select.py, number.py
  core/        Ren Python utan HA-beroenden: planerare, solprognos, förbrukningsprognos
  drivers/     En fil per växelriktare: base.py, foxess_modbus.py, foxess_cloud.py
```

- **core** tar in siffror (priser, prognoser, batterinivå) och ger tillbaka en plan: läge och effekt per kvart. Det går att testa utan Home Assistant.
- **drivers** översätter planens beslut till en viss växelriktare. Alla har samma fyra funktioner: läs tillstånd, ladda från nät, håll nivå, gå tillbaka till normalläge.
- **coordinator** samlar data från HA, anropar planeraren, publicerar planen som sensorer och anropar driven. Står styrningen på skuggläge sker det sista steget inte.

## Formuläret (config flow)

1. Välj växelriktare: FoxESS Modbus eller FoxESS Cloud.
2. AXOS letar själv upp rätt entiteter (batterinivå, effekt, elpris) och du bekräftar.
3. Batteristorlek, lägsta och högsta nivå. Position hämtas från HA:s hemposition.
4. Skuggläge är på som standard.

## Säkerhet

- Skuggläge som standard.
- Går tillbaka till normalläge när integrationen stängs av eller startas om.
- Dead man's switch: slutar planen uppdateras återgår växelriktaren till normalläge.
- API-nycklar sparas i HA:s config entry, aldrig i filer.

## Etapper

1. Dra ut planeraren till `core/` med tester. **Klart.** `core/planner.py` kör mot riktig HiGHS-lösare, 10 tester. Obs: PuLP 4.x har ett nytt API, så `pulp>=2.8,<3` ska pinnas i manifestet.
2. Integrationens skelett: formulär, coordinator, plansensor i skuggläge. **Klart** (tester mot Home Assistants testramverk). Kvar i 2b: solprognos och lasthistorik från HA:s statistik.
3. Styrning via Modbus med säkerhetsfunktionerna.
4. FoxESS Cloud-driven .
5. Jämförelse mot Self Use och månadssammanfattning (från HA:s statistik).
6. Dashboard, HACS-paketering, installationsguide.

## Elbil (gäller alla, oavsett tid på dygnet)

Ett fast nattlås passar inte alla: vissa laddar bilen på dagen. Därför skyddas batteriet när bilen laddas, inte vid en viss klockslag.

- **Laddboxens effektsensor** anges i formuläret (valfritt, fungerar med alla laddboxar som har en effektsensor i HA). Saknas den räknas en kraftig ökning av husets last som billaddning.
- **Under billaddning** fryser AXOS batterinivån (batteriet urladdas inte in i bilen) och släpper skyddet en stund efter att laddningen slutat. Tröskeln ställs in (förvalt 1,5 kW).
- **Planeraren** räknar husets last utan bilen, så att en laddning inte lär in som normal förbrukning. Redan på plats i `data.py`.
- **Nattlås** finns kvar som ett valfritt val (frys batteriet vissa timmar), av som standard.
- Senare: bilen som flexibel last som planeraren själv schemalägger (billigaste timmarna).

Skyddet ligger i etapp 3 (styrning). Inställningarna finns redan i formuläret.

## Etapp 2c: autokalibrering under skuggläget

Skuggläget (AXOS planerar men styr inget) är också inlärningstiden. Inget behöver fyllas i
för hand; AXOS startar med standardvärden och förfinar dem i tre steg.

| Tid | Vad AXOS lär sig | Hur |
|-----|------------------|-----|
| Dag 0 | Plats, batteriets kapacitet, min/max-SoC, max effekt | Läses från Home Assistant och växelriktaren |
| Vecka 1–2 (grov) | Batteriets verkningsgrad, solpanelernas väderstreck och lutning, husets grundlast | Energi in/ut över tid; produktionens toppar mot väderdata. Grova steg, t.ex. väderstreck i 45-graderssteg |
| Vecka 3–8 (fin) | Finjustering av väderstreck, lutning och skuggning per timme | Fler dagar och fler väderlägen ger bättre anpassning |

Regler:
- Varje inlärt värde visas som sensor/attribut så att användaren ser vad AXOS har kommit fram till,
  och kan åsidosätta det under avancerade inställningar.
- Ett värde ändras bara om det nya är tydligt bättre (annars hoppar planen fram och tillbaka).
- Saknas energisensorer används försiktiga standardvärden (verkningsgrad ca 90 % tur och retur).
- Nätavgift och energiskatt kan inte läras in; de väljs från en lista över nätbolag eller anges en gång.
- Idag mäter vi i skuggläge hur mycket planen hade sparat jämfört med verkligt utfall, och
  kalibreringen kan jämföras mot samma mått.

### Auto eller manuellt per inställning

Varje värde som AXOS kan lära sig har valet **Auto** eller **Manuellt**:

| Inställning | Auto hämtar/lär från | Manuellt |
|-------------|---------------------|----------|
| Batteriets storlek (kWh) | Växelriktaren, annars uppmätt | Ange kWh |
| Max laddeffekt / urladdningseffekt | Växelriktaren, annars uppmätt | Ange kW |
| Verkningsgrad | Energi in/ut över tid | Ange % |
| Solpanelernas väderstreck | Produktion mot väderdata | Ange grader eller väderstreck |
| Solpanelernas lutning | Produktion mot väderdata | Ange grader |

Regler:
- Auto visar en tydlig text: "AXOS lär sig detta själv. Det kan ta upp till 8 veckor att bli exakt. Under tiden används ett grovt värde."
- Manuellt gäller direkt, och AXOS slutar lära sig det värdet.
- Man kan byta mellan Auto och Manuellt när som helst. Vid byte till Auto börjar inlärningen om.
- Det lärda värdet och hur säkert det är visas som sensor, så att man ser när man kan lita på det.
- Den som vill ha bra plan direkt anger värdena manuellt och kan hoppa över inlärningstiden.

### Två lager av inlärning (alltid på)

1. **Modellen** (Auto eller manuellt): batteriets storlek och effekt, verkningsgrad, solpanelernas väderstreck och lutning.
2. **Över/underskott** (alltid på, även när allt är manuellt): korrigeringsfaktor för solprognosen (solar_forecaster), lastprognosen
   och inlärd verkningsgrad (±10 %). Rättar det som modellen inte fångar.

Ordning: modellen lärs först. När riktning eller lutning ändras nollställs korrigeringsfaktorn och börjar om på det som blir kvar,
så att de två lagren inte jagar samma fel.

### Inlärningens prioritetsordning (solen)

1. **Väderstreck** först. Startvärde söder (180°), eller läst från en befintlig solprognos i HA (t.ex. Forecast.Solar).
   Brukar kräva 1–2 veckor med några soliga dagar; i december längre. Resultatet visas med säkerhetsnivå.
2. **Korrigeringsfaktorn** (alltid på), som rättar det modellen inte fångar.
3. **Lutning** sist, lugnt i bakgrunden över säsongerna. Standard 35°, eller läst från befintlig solprognos.
   Planen fungerar bra utan exakt lutning, eftersom den bara behöver veta hur mycket solen ger vilka timmar.

Befintliga inställningar (plats, väderstreck, lutning, effekt) läses från HA när de finns, så att användaren slipper skriva dem igen.

## Etapp 2d: Enkel installation (före publikt släpp)

Mål: en ny användare som just fått igång Home Assistant ska kunna installera AXOS via HACS utan terminal,
och svara på högst **fyra frågor**: växelriktare, prissensor, batterinivå och husets effekt.

- **Bättre gissning av sensorer:** prioritera FoxESS Modbus/Cloud, aldrig EMHASS-sensorer eller kopior (`W`-sensorer
  som heter "EMHASS ..."). Visa gissningen, men låt användaren ändra.
- **Förutsättningskontroll först:** finns prisintegration (Nord Pool)? Finns växelriktaren i HA? Saknas något säger
  formuläret vad, med länk, i stället för tomma listor.
- **Batteri:** läs storlek och effekt från växelriktaren när det går, annars "Auto" (lärs in, se etapp 2c).
- **Avgifter:** välj nätbolag från en lista med standardvärden; annars ett genomsnitt som kan ändras senare.
  Skuggläget styr inget, så ungefärliga värden är ofarliga till att börja med.
- **Plats, väderstreck, lutning:** läs från Home Assistant och Forecast.Solar.
- **Solprognos utan Forecast.Solar:** hämta själv från Open-Meteo med platsen från Home Assistant.
- **Installation:** `hacs.json`, release, README med tre steg (Ladda ner, Starta om, Lägg till) och en lista med förutsättningar.

## Princip: inte som EMHASS

Enkelhet är ett krav, inte en bonus. Varje ny funktion ska klara samma test: kan en ny användare använda den utan att
öppna en fil eller en terminal? Annars göms den under avancerade inställningar eller byggs om.
Sensorgissningen kan missa hos andra; därför finns diagnostik (nedladdning i HA) som visar sensornamn utan värden,
så att vi kan lägga in användarnas listor som nya tester i `tests/test_guess.py`.

## Maxeffekt: manuellt eller auto (drivrutiner)

Inga gränser får vara inbyggda i drivrutinerna. Lägsta och högsta laddnivå samt maxeffekt kommer från kundens
inställningar. Maxeffekten kan vara:

- **Manuell:** kunden skriver in värdet och AXOS använder exakt det.
- **Auto:** AXOS börjar på ett försiktigt värde (detekterat eller inskrivet) och lär sig det verkliga taket
  (`core/power_learn.py`): begär den full effekt och batteriet levererar det provar den 5 % högre, och levererar
  batteriet mindre än begärt har taket hittats. Så hittas t.ex. 6,3 kW även om kunden skrev 6 kW. Mätpunkter nära
  fullt batteri (över 90 %) räknas inte, eftersom effekten då avtar av naturliga skäl. Inlärningen slutar när taket
  är funnet och kan startas om (`reset`).

## Princip: ska passa alla hushåll, inga misstag

AXOS är till för allmänheten, inte för ett hushåll. Därför gäller för allt vi bygger:

1. **Inget är inbyggt för ett visst hem.** Batteristorlek, effekt, lägsta och högsta nivå, solanläggning,
   huvudsäkring, bil och avgifter kommer alltid från kundens inställningar eller mäts upp. Fungerar det för
   ett litet batteri med liten anläggning ska det fungera lika bra för ett stort, med eller utan bil, och
   för den som skaffar bil senare.
2. **Varje inmatning har tre skydd:** rimlighetskontroll med tydligt felmeddelande, Auto där det går att mäta,
   och kontroll i efterhand som varnar om det kunden skrev inte stämmer med det AXOS ser.
3. **Hushållsmatris i testerna** (`tests/test_households.py`): samma regler körs mot många olika påhittade
   hushåll. Hittas ett fel där hade en riktig kund fått det. Nya hushållstyper läggs till när vi lär oss om dem.
4. **Ärlighet om vad som är verifierat:** README listar vilken utrustning som är testad på riktigt. Allt annat
   är ännu inte bekräftat, och användaren ska få veta det.
5. **Skuggläge först, sedan övervakad styrning:** ingen ska behöva lita blint på AXOS.

## Anläggningsmodellen: AXOS lär sig dagens anläggning

Batterier och solpaneler åldras och en ny bil kan ladda helt annorlunda. Planeraren (HiGHS) ska därför få
parametrar ur en modell som uppdateras av det som mäts, inte av siffror från installationsdagen
(`core/installation_model.py`):

| Del | Hur den lär sig | Skydd |
|---|---|---|
| Batteriets kapacitet | energi in och ut jämförs med ändringen i batterinivå över stora svängningar, medianen av nyliga mätningar (max 90 dygn gamla) styr planeringen | orimliga mätningar kastas, kräver minst 3 mätningar. **Hälsan visas som information, inte som varning** (garantier räknar med ca 2,7 % per år, t.ex. 60 % efter 15 år). Varning bara om kapaciteten i varmt väder är under 70 % av inskrivet, om den tappar mer än 6 % per år över minst fyra månader, eller (som felaktig inställning) om den är under 55 % eller över 125 % av inskrivet. Kyla sänker kapaciteten tillfälligt: på vintern säger AXOS att den väntar med slutsatser och fortsätter lyssna så att kapaciteten syns komma tillbaka till våren |
| Bilens laddprofil | median av laddeffekten per laddning, de senaste 10 laddningarna räknas, laddningar som liknar varandra (inom 30 %) räknas som samma bil så att flera bilar hålls isär | korta blippar är inte laddningar, tröskeln ligger under den långsammaste nyliga laddningen, ny bil ger ny profil |
| Maxeffekt | `core/power_learn.py` | blir aldrig färdig: sänker direkt om batteriet levererar mindre (åldrande), provar uppåt igen var 30:e dag (uppgradering) |
| Solprognos | korrektionsfaktor per tid och säsong, äldre data väger mindre (tidskonstant 150 dagar) | krymper mot 1,0 när underlaget är litet |

Inte inkopplat än: matning av energiräknare till kapacitetsmodellen, persistens mellan omstarter och att planerarens
parametrar räknas om dagligen ur modellen.

**Regel: inget lärande blir någonsin färdigt.** Anläggningar förändras långsamt (batteriet åldras, träd växer,
paneler tappar effekt, en ny bil kommer). Varje inlärning måste därför fortsätta lyssna, låta äldre data väga
lättare och kunna öppna sig igen. Test: långsamma förändringar över flera år (`test_works_slowly_for_drift_over_years`).
