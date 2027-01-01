<p align="center"><img src="docs/assets/axos-logo.png" width="520" alt="AXOS – Adaptive Extended Operating System"></p>

# AXOS Energy

[English](README.md) · **Svenska** · Jämförelse med EMHASS: [docs/AXOS-vs-EMHASS.md](docs/AXOS-vs-EMHASS.md)

**Ett öppet energisystem för hemmet i Home Assistant.** AXOS tittar på elpriset, solprognosen och hur ditt hus förbrukar el, och styr hemmabatteriet så att du köper el när den är billig, använder din egen sol när den finns och säljer när det lönar sig. Sedan planerar den billaddningen så att bilen alltid hinner bli klar, på de billigaste timmarna och med husbatteriet orört.

Byggt av Joakim Höökvide. Öppen källkod (AGPL-3.0) och gratis. Allt körs lokalt i din Home Assistant, och du behöver varken konto eller molntjänst hos oss. Byggt i Sverige och provat här (elområden SE1–SE4, Nord Pool och svenska avgifter). Från 4.0 läser AXOS också andra länders prisintegrationer, valuta och moms; se [Länder och priskällor](#länder-och-priskällor).

> **Status: tidig version.** Det mesta är testat mot simulerad hårdvara och låtsasenheter. Optimeraren har styrt ett riktigt batteri sedan september 2026 (som AXOS sedan december 2026). Exakt vad som är provat på riktiga anläggningar står i tabellen "Testat med". Börja i skuggläge (se nedan).

## Innehåll

1. [Vad AXOS gör, i prioritetsordning](#vad-axos-gör-i-prioritetsordning)
2. [Så fungerar det](#så-fungerar-det)
3. [Krav](#krav)
4. [Installation](#installation)
5. [Första veckan: skuggläge](#första-veckan-kör-i-skuggläge)
   - [Dashboard](#dashboard) och [Jämförelse med andra system](#jämförelse-med-andra-system-till-exempel-emhass)
6. [Sol](#sol)
7. [Batteriet](#batteriet)
8. [Billaddning](#billaddning-i-detalj)
   - [Effektavgift: kapa effekttoppar](#effektavgift-kapa-effekttoppar)
9. [Säkerhet: vad som händer när något går fel](#säkerhet-vad-som-händer-när-något-går-fel)
10. [Testat med och vad som stöds i dag](#testat-med)
11. [Tester, diagnostik och bidrag](#tester-diagnostik-och-bidrag)
12. [Vår princip om jämförelser](#vår-princip-om-jämförelser)
13. [Licens och ansvar](#licens-och-ansvar)

## Vad AXOS gör, i prioritetsordning

AXOS är byggt i tre led. Sol och batteri är kärnan, och bilen kommer ovanpå. Bilen planeras alltid efter de två första.

### 1. Sol

- **Prognos för din anläggning.** Solprognosen kommer från Forecast.Solar, Open-Meteo eller medelvärdet av båda, med dina panelers lutning, riktning och effekt.
- **AXOS lär sig dina paneler.** Den jämför prognosen med vad anläggningen faktiskt producerade (upp till ett år bakåt, nyare dagar väger tyngre) och rättar prognosen därefter. Stryper växelriktaren själv produktionen blir inlärningen lite försiktigare.
- **Egen sol först.** Planen låter solen ladda batteriet och täcka huset i första hand. Hinner solen fylla batteriet, väntar AXOS in solen i stället för att köpa el.
- **Sälj när det lönar sig.** Överskottet exporteras när försäljningspriset är bättre än att spara det. Dina avdrag och din nätnytta för såld el räknas in.
- **Två källor, en reserv.** Har du valt båda solkällorna och en av dem slutar svara, använder AXOS den andra. Kommer ingen prognos alls planerar AXOS försiktigt, som om solen inte skiner.

### 2. Batteriet

- **En plan för varje kvart.** AXOS räknar ut vad batteriet ska göra under varje 15-minutersperiod så långt framåt som priserna är kända (normalt till i morgon kväll när morgondagens priser kommit). Det är en optimering: planen ger lägsta totala kostnad med den solprognos, den förbrukningsprognos och de priser som finns just nu. Planen räknas om var 15:e minut från batteriets faktiska nivå, så den rättar sig själv om något går annorlunda än väntat.
- **Fyra lägen.** Normalläge (batteriet täcker huset), håll nivån (spara batteriet till dyrare timmar), ladda från nätet när elen är billig, och sälj till nätet när det lönar sig.
- **Riktiga priser.** Planen räknar med hela elpriset: spotpriset från din prisintegration, moms, elhandelsavgift, nätets överföringsavgift och energiskatt, och för såld el dina avdrag och din nätnytta. Din faktura avgör vad som är rätt: [docs/FAKTURA-PROMPT.md](docs/FAKTURA-PROMPT.md) hjälper dig läsa ut siffrorna.
- **Slitage och förluster räknas in.** Varje kWh som går genom batteriet kostar slitage (förvalt 0,25 kr per kWh åt varje håll) och förlorar lite energi i laddning och urladdning. AXOS laddar och laddar ur när vinsten är större än slitage och förluster tillsammans. Verkningsgraden mäter AXOS själv ur batteriets energiräknare (se tabellen under [Första veckan](#första-veckan-kör-i-skuggläge)). Tills den är uppmätt räknar planen med 95 % in och 95 % ut.
- **Förbrukningsprognos.** AXOS läser husets historik ur Home Assistant och bygger en prognos efter klockslag, veckodag och kalender. Har huset ännu ingen historik räknar AXOS med nuvarande förbrukning.
- **Lugn styrning.** Korta växlingar på under 30 minuter jämnas ut, så att växelriktaren får arbeta i lugna block. En ensam dyr kvart där urladdning verkligen lönar sig behålls. AXOS skriver till växelriktaren bara när något ska ändras.
- **Effekttoppar kapas** (valfritt). Har ditt nätbolag en effektavgift håller AXOS koll på månadens toppar, låter batteriet täcka huset när det annars blir en ny dyr topp och lägger nätladdning och billaddning så att de inte skapar nya toppar. Se [Effektavgift](#effektavgift-kapa-effekttoppar).
- **Säkringen skyddas.** Planen håller nätladdningen inom huvudsäkringen, och belastningsskyddet följer husets verkliga last (per fas om elmätarens strömsensorer finns) och sänker laddningen direkt om till exempel bastun slås på.
- **AXOS lär sig batteriet.** Verklig kapacitet mäts ur energiräknare och batterinivå och följer batteriets åldrande. AXOS skiljer vinterkyla från slitage. Faller kapaciteten onormalt snabbt får du en varning. Verklig maxeffekt hittas genom att AXOS försiktigt provar uppåt och sänker direkt om batteriet levererar mindre. Det sker när AXOS styr (se [Vad AXOS lär sig](#vad-axos-lär-sig-i-skuggläge-och-när-den-styr)).
- **Nattlås och tysta timmar.** Du kan låsa batteriet under vissa timmar, till exempel natten, så att det bara laddas ur utanför dem.
- **Batterityp.** Välj LFP, annat litium eller vet inte. AXOS varnar om den högsta nivån du valt passar dåligt för typen.

### 3. Bilen

Bilen planeras sist, och husbatteriet används till huset. Planen låter husbatteriet täcka husets egen last och laddar bilen från nät och sol. "Skydda batteriet när bilen laddas" fryser dessutom batteriet i realtid när bilen laddar vid sidan av planen, till exempel via laddboxens egen app.

- Laddning på de billigaste kvartarna så att bilen är klar i tid, med marginal.
- Mål i procent, klar-tid (egen på helger), engångsmål, miniminivå som laddas direkt oavsett pris, och "Ladda bilen direkt".
- Formuläret förklarar sina invändningar om något går ihop dåligt, och en kryssruta döljer förklaringarna om billaddning när du läst dem.
- Eget maxpris, tidsfönster, ett sammanhängande block (för bilar som vill ladda i ett svep), flera bilar på en laddbox, bara solöverskott, stopp vid målet och extra laddning när elen är nästan gratis.
- Valfritt: AXOS ställer in laddströmmen så att bilen och husbatteriet tillsammans håller sig under huvudsäkringen och effektgränsen, per fas.
- Bilen blir alltid laddad: vid minsta osäkerhet släpper AXOS laddboxen, och den laddar som den alltid gjort. Säkringen gäller ändå.

Detaljer finns under [Billaddning i detalj](#billaddning-i-detalj).

### Övrigt som AXOS gör

- **Hittar dina sensorer** själv i installationsguiden och frågar efter resten.
- **Förklarar sig.** Planen, bilens status och eventuella problem syns som sensorer på AXOS-enheten, bland annat "Batteriplan", "Billaddning", "Billaddning problem", "Inlärda värden" och "Jämförelse".
- **Varnar.** Notis i Home Assistant, och pushnotis till telefonen om du väljer en notifieringstjänst: när bilen riskerar att bli för lite laddad, när laddboxen försvann under en paus, när AXOS har släppt styrningen, när batteriets kapacitet avviker och när avgifterna ser fel ut (till exempel öre i stället för kronor). Notisen säger vad som är fel och var: **ingen kontakt** med en viss integration (och när kontakten är tillbaka), **någon annan styr** växelriktaren (och vilken inställning som ändrades), **batteriet laddar inte** fast AXOS beordrat laddning (efter tio minuter utan effekt), och **AXOS styr inte** när Styr batteriet inte går att slå på eller inte kom igång efter en omstart, med orsaken.
- **Kontrollerar dina inställningar.** Formuläret förklarar direkt om något verkar orimligt eller motsäger något annat.
- **Diagnostik.** En fil du själv kan ladda ner och bifoga i ett ärende. Den innehåller bara sensorernas namn, enhet och typ.

## Så fungerar det

- Installation via Marketplace och en kort guide i Home Assistant. Integrationen ställs in i formulär.
- AXOS startar i **skuggläge**: den planerar och visar planen, och styr först när du slår på "Styr batteriet". Vi rekommenderar skuggläge första veckan, och du kan slå på styrningen när du vill.
- Planeringen är en optimering som löses lokalt i din Home Assistant (PuLP och HiGHS). Allt stannar hos dig.
- Går något fel släpper AXOS styrningen, och växelriktaren går tillbaka till sitt vanliga läge.
- Två lager: `core/` är ren Python (planerare, prognoser, inlärning) och kan testas för sig, och `drivers/` översätter planens beslut till en viss växelriktare. Se [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Krav

- Home Assistant
- En solprognos: Forecast.Solar (integration i Home Assistant) med dina panelers lutning, riktning och effekt, eller Open-Meteo som källa i AXOS egna inställningar. Med solprognos kan AXOS räkna med din egen sol.
- Elpris från en prisintegration i Home Assistant. I Sverige: HACS-integrationen [custom-components/nordpool](https://github.com/custom-components/nordpool) eller den officiella [Nord Pool-integrationen](https://www.home-assistant.io/integrations/nordpool) (Tibber fungerar också). Andra länder: se [Länder och priskällor](#länder-och-priskällor). AXOS väljer själv den som passar ditt elområde.
- En växelriktare som går att styra. FoxESS styrs via Modbus eller FoxESS Cloud (testat). Huawei, Sungrow, SolarEdge, GoodWe, SolaX, Deye/Sunsynk, Victron, Enphase, Tesla Powerwall, sonnen och GivEnergy finns som egna val i guiden men är inte provade på riktigt än, se [docs/MARKEN.md](docs/MARKEN.md). Andra märken väljer "Annan växelriktare" i guiden: har växelriktaren en väljare (select) för arbetsläge i Home Assistant, och gärna en laddeffekt och en lägsta nivå, kan AXOS styra den. Den vägen är ny och väntar på sitt första riktiga märke.
- För billaddning (valfritt): en på/av-brytare för laddboxen, helst en effektsensor för laddboxen och bilens batterinivå.


## Länder och priskällor

AXOS frågar så lite som möjligt. Ur Home Assistant (Inställningar → System → Allmänt) läser den:

- land och valuta,
- tidszon,
- hemmets position, som ger elområdet (SE1–SE4, NO1–NO5, DK1/DK2, Italiens zoner; ett område i övriga länder),
- vilka prisintegrationer som är installerade.

Det blir förslag i installationen: priskällan för ditt elområde, momsen för landet och avgiftsfält i din valuta. Du kan ändra allt. Nära en gräns mellan elområden kan förslaget bli fel. En priskälla för ditt område går före en som tydligt gäller ett annat område eller en annan valuta.

**Energiskatten** finns bara inbyggd för Sverige (36,0 öre/kWh 2026, 45 öre med moms). Norr om 64:e breddgraden, där alla kommuner har nedsatt skatt, föreslås den nedsatta nivån (33 öre med moms). Mellan 61,5 och 64 grader föreslås den vanliga nivån med en påminnelse om att den kan vara lägre. I andra länder, eller om Home Assistant inte räknar i kronor, fylls skatten inte i. Den beror där ofta på nätbolag och avtal, och AXOS gissar hellre inte. AXOS kan inte själv se när en skatt eller avgift ändras. Den första veckan i januari kommer därför en notis som påminner om att kontrollera värdena mot årets första faktura. Den svenska siffran uppdateras i nya versioner. Det värde du själv skrivit in gäller alltid.

| Priskälla | Länder | Vad AXOS läser | Pris som |
|---|---|---|---|
| Nord Pool (officiell och HACS) | Norden, Baltikum, delar av Europa | tjänsten `get_prices_for_date` / attributet `raw_today` | spot (AXOS lägger på avgifter) |
| Tibber | SE, NO, DE, NL | tjänsten `tibber.get_prices` | Tibbers totalpris med moms |
| Energi Data Service | DK | attributet `raw_today` | med moms |
| EPEX Spot | DE, AT, FR, BE, NL, GB | Market Price-sensorns `data` | spot utan moms |
| ENTSO-E | hela Europa | `prices_today` / `prices_tomorrow` | spot utan moms |
| EnergyZero, easyEnergy | NL | tjänsterna `get_energy_prices` / `get_energy_usage_prices` | spot utan moms |
| Frank Energie | NL | marknadsprissensorns `prices` | spot utan moms |
| OMIE (HACS och officiell) | ES, PT | `today_hours` / `tomorrow_hours`, eller tjänsten `omie.get_prices_for_date` | spot utan moms |
| PVPC | ES | `price_00h` … | energipris utan moms |
| Octopus Energy | GB | händelserna `*_current_day_rates` / `*_next_day_rates` | hela priset (inga avgifter läggs på) |
| Amber Electric | AU | prognosen `forecasts`, säljpris från `feed_in` | hela priset |

Med "hela priset" lägger AXOS inte på några avgifter. Säljpriset tas från källans exportserie. Finns ingen räknas såld el som 0.

Priskällans valuta måste vara samma som Home Assistants, eftersom avgifterna anges i den. Annars planerar AXOS inte och säger varför. Avgifterna sparas med valutan de skrevs in i. Byter du valuta i Home Assistant ber AXOS dig kontrollera och spara om avgifterna innan den planerar igen. Sparade kostnader nollas vid ett valutabyte i stället för att blandas.

**Ärligt läge:** formaten är byggda efter varje integrations källkod och testade mot den, inte mot riktiga installationer i de länderna. I Sverige är Nord Pool provat på riktigt. Övriga källor behöver en användare som provar innan de kallas provade.

## Installation

1. *Inställningar > Marketplace > Lägg till från länk* och skriv `753mhz-source/Axos-Energy` (typ: Integration). Installera AXOS Energy och starta om Home Assistant. Har du Home Assistant 2026.10 eller äldre lägger du i stället till `https://github.com/753mhz-source/Axos-Energy` som anpassat arkiv i HACS. Utan HACS: ladda ner `axos_energy.zip` från senaste releasen och packa upp den i `config/custom_components/axos_energy`.
2. *Inställningar > Enheter och tjänster > Lägg till integration > AXOS Energy* och följ guiden: växelriktare, sensorer, batteri, huvudsäkring, effektavgift och avgifter. Varje sida har högst fem frågor och visar hur många steg som är kvar. AXOS har gissat det mesta, så oftast kontrollerar du bara och trycker Skicka.
3. Läs sista sidan i guiden ("Klart – läs detta"). Kör i skuggläge en vecka.
4. Under *Konfigurera* finns en meny med korta avdelningar: avgifter, såld el och slitage, batteri, växelriktaren (bara för märken där flera kan finnas), huvudsäkring, effektavgift, sol, bil och laddbox, laddregler, tider, sol och billig el, laddström till laddboxen, fler bilar, jämförelse och notiser. Ändringarna sparas när du väljer *Spara och stäng*.

Efter ett dygn kommer en notis, **Kontroll efter installationen**, som säger vad som ser rätt ut och vad du bör kontrollera. Guiden, Konfigurera och notiserna finns på svenska och engelska och följer språket i din Home Assistant-profil (övriga språk får engelska).

Förvalen är försiktiga. Vill du läsa ut avgifterna ur din elfaktura finns en färdig hjälp i [docs/FAKTURA-PROMPT.md](docs/FAKTURA-PROMPT.md).

## Första veckan: kör i skuggläge

Brytaren "Styr batteriet" är av när AXOS installeras. Då planerar AXOS och visar planen, och växelriktaren sköter sig som vanligt. Vi rekommenderar ungefär en vecka så: AXOS lär sig ditt hus, din sol och ditt batteri, och du kan jämföra planen med vad som faktiskt händer. Slår du på styrningen tidigare får du en påminnelse om rekommendationen.

Efter ett dygn får du en notis, **Kontroll efter installationen**, som säger vad som ser rätt ut och vad du bör kontrollera: batterinivån som aldrig ändras eller ligger utanför 0–100 %, husets effekt som alltid är 0 eller verkar vara i W fast enheten säger kW, sol mitt i natten och elpris som saknas. Den kommer en gång.

### Vad AXOS lär sig i skuggläge, och när den styr

Det här är hela listan, och den testas (`tests/test_shadow_learning.py`):

| Vad AXOS lär sig | I skuggläge (Styr batteriet av) | När AXOS styr |
|---|---|---|
| **Din förbrukning** (mönster efter klockslag och veckodag) | Ja. Läses ur Home Assistants egen statistik, även bakåt i tiden. | Ja, samma. |
| **Solen** (prognos mot vad panelerna faktiskt gav) | Ja, med en solprognos och en sensor för solproduktion. | Ja, samma. |
| **Batteriets kapacitet och hälsa** | Ja, med energiräknarna för laddat och urladdat samt batterinivån (AXOS hittar dem själv eller så pekar du ut dem). En mätning görs när nivån ändrats minst 30 procentenheter, eller när flera fönster på minst 20 enheter i samma riktning tillsammans blir 30 (så mäts även ett batteri som bara går mellan 40 och 60 %), vem som än styr batteriet. Efter tre mätningar använder planen det uppmätta värdet. | Ja, samma. |
| **Bilens laddprofil** | Ja, med laddboxens effektsensor. AXOS ser vad bilen faktiskt drar. | Ja. Dessutom används den inlärda laddningströskeln i styrningen. |
| **Batteriets maxeffekt** | Startvärdet gäller (det du skrev in eller det som hämtades). Maxeffekten mäts under nätladdningar som AXOS själv begär, och sådana sker när AXOS styr. `max_power_settled` står därför på `false` i skuggläge. | Ja. AXOS provar uppåt i steg om 5 % under nätladdningar. Vill planen inte ha full effekt (vanligt en vinter med jämna priser) gör AXOS en kort provladdning högst en gång per dygn, under 65 % och aldrig med mer energi än planen ändå tänkte köpa i blocket. Sänks laddningen av effektavgiften eller säkringen lärs ingenting. AXOS sänker direkt om batteriet levererar mindre, och provar uppåt igen efter en vecka. Efter en tydlig sänkning (till exempel en mycket kall natt med batteriet i ett kallt utrymme) provar AXOS igen redan nästa dygn, och sedan varje vecka. Planen räknar med den effekt batteriet bevisligen har levererat, så ett försök uppåt påverkar bara styrningen. AXOS räknar med att batteriet får lite mindre än det växelriktaren tar från nätet (omvandlingsförlusten, ofta 3–6 %) och lär sig den verkliga förlusten. |
| **Verkningsgraden** (förluster vid laddning och urladdning) | Ja, ur energiräknarna, vem som än styr batteriet. AXOS väntar på ett helt varv (minst tre fjärdedelar av kapaciteten in och ut, och batterinivån tillbaka nära där den började) och räknar förlusten. Efter fem sådana varv, ofta 1–3 veckor, börjar planen använda det uppmätta värdet. Tills dess gäller 95 % in och 95 % ut. | Ja, samma. |
| **Elpriserna** | Hämtas färska varje dag. | Samma. |
| **Hur väl växelriktaren följer kommandona** | Visas när AXOS styr, eftersom det är då AXOS skickar kommandon. | Syns direkt: sensorerna visar vad AXOS bad om och vad växelriktaren gör, och AXOS larmar om växelriktaren slutar svara. |

### Allt AXOS lär sig är synligt

Vår princip: **allt AXOS lär sig om din anläggning visas för dig.** Det finns på tre ställen:

1. **Dashboard-kortet "Vad AXOS har lärt sig om din anläggning"** visar varje värde i klartext, inklusive de enskilda mätningarna (de senaste fem av varje sort).
2. **`sensor.axos_inlarda_varden`** har alla värden som attribut: batteriets kapacitet med varje mätning (tid, kWh, varmt eller kallt väder), verkningsgraden med varje mätning, maxeffekten (det planen räknar med, det batteriet senast klarade, omvandlingsförlusten och när nästa försök uppåt sker) och om den är uppmätt eller ett startvärde, bilens laddningar och profiler, solinlärningen (hur mycket AXOS rättar prognosen och hur säker den är), förbrukningsunderlaget och AXOS egen bokföring (vilka aviseringar som skickats). Sensorn visar de 20 senaste mätningarna av varje sort och alltid det totala antalet.
3. **Filerna AXOS sparar** ligger i Home Assistants `.storage` och är vanlig läsbar text:
   - `axos_energy_model_<id>`: batteriets kapacitet, verkningsgrad, maxeffekt, bilens laddningar och AXOS bokföring över aviseringar. Allt detta visas på sensorn ovan.
   - `axos_solar_state.json`: solhistoriken (prognos mot verklig produktion, upp till ett år). Syns som antal, kvalitet och rättning på sensorn.
   - `axos_energy_comparison_<id>`: jämförelsens räknare. Syns i jämförelsekortet och på `sensor.axos_jamforelse`.
   - `axos_energy_ev_charger_<id>`: att AXOS har pausat laddboxen, så att den slås på igen efter en omstart.
   - `axos_energy_driver_<id>`: växelriktarens ursprungliga urladdningsgräns, så att AXOS kan sätta tillbaka den.
   - `axos_energy_feedback`: att installationsnotisen redan har visats.

   Förbrukningen räknar AXOS fram från Home Assistants egen statistik varje gång, så den ligger kvar där den alltid legat.

Löftet testas: `tests/test_learned_visible.py` larmar om AXOS skulle spara en ny sorts inlärd data i modellfilen som sensorn inte visar.

Om verkningsgraden: det uppmätta värdet är vad räknarna visar, alltså **den verkliga förlusten för din ekonomi**, inklusive batteriets egen förbrukning. Den kan därför bli lite lägre än tillverkarens datablad, som mäter under idealiska förhållanden. AXOS sorterar bort fysiskt omöjliga mätningar och håller värdet som planen får inom tio procentenheter från 95 % per håll (högst 99,5 %). Kapacitetsmätningen och jämförelsen mellan system använder samma värde som planen, så att allt räknar likadant.

I praktiken: planen i skuggläge räknar med startvärdet för maxeffekten, så ett lågt startvärde ger en lite försiktigare plan. En vecka i skuggläge visar att planerna är rimliga. Hur din växelriktare reagerar ser du första gången du slår på styrningen, så gör det gärna dagtid och följ den första nätladdningen.

## Dashboard

**AXOS i sidomenyn:** efter installationen finns "AXOS" i Home Assistants sidomeny: fem flikar (Live, Energi, Strategi, Styrning och Mer) med flytande meny längst ner, elpris med plan, batteri, ekonomi per dag, vecka, månad och år, strategijämförelse, väder och månadssammanfattning. **Inget behöver installeras från HACS.** Korten följer med AXOS (`axos-tile-card`, `axos-graph-card` och `axos-style-card`). Diagrammen ritas med ApexCharts 3.50 (MIT-licens), som följer med integrationen. Diagrammens CSS kommer från apexcharts-card 2.1.2 (MIT-licens), så att de ser likadana ut. Går den stora dashboarden inte att bygga visar AXOS en enklare dashboard i stället.

Dashboarden byggs när du öppnar den, med dina sensorer ifyllda. Inget behöver klistras in, och den kan inte redigeras (gör en egen enligt nedan om du vill ändra). AXOS räknar själv ut effekter och dagens energi (sol, huset, köpt, sålt, laddat, urladdat, nätkostnad och exportintäkt) som egna sensorer, så dashboarden fungerar oavsett märke på växelriktaren. Batteriets tecken (laddning eller urladdning) lär sig AXOS av hur batterinivån ändras. Dashboarden stängs av under **Konfigurera → Notiser → Visa AXOS i sidomenyn**.

**Språk:** korten och dashboarden finns på alla språk som Home Assistant har (64 stycken) och följer språket i din Home Assistant-profil. Datum och tal skrivs på ditt språks sätt. Flaggan uppe till höger i AXOS-huvudet växlar mellan två språk: ditt språk och engelska. Har du engelska i Home Assistant blir det andra språket ditt lands språk (enligt **Inställningar → System → Allmänt → Land**), om det finns, annars visas bara engelska. Rubriker, knappar, statusord och nyckeltal är översatta till alla språk. Längre förklarande meningar finns på svenska och engelska, och på övriga språk visas de på engelska. Guiden, Konfigurera och notiserna finns på svenska och engelska (övriga språk får engelska). Texter som AXOS själv skriver i sensorerna, till exempel varför AXOS gör något, är på svenska. Översättningarna är gjorda med AI och inte granskade av personer som har språken som modersmål. Rättelser tas gärna emot på GitHub.

Färdig dashboard finns också i `dashboard/axos-dashboard.yaml`. Den använder Home Assistants egna kort och fungerar direkt efter installationen.

1. Gå till **Inställningar → Dashboards → Lägg till dashboard** och skapa en tom dashboard.
2. Öppna den, tryck **⋮ → Redigera**, sedan **⋮ → Rå konfigurationseditor**.
3. Markera allt, klistra in innehållet i `axos-dashboard.yaml` och tryck **Spara**.

Dashboarden visar vad AXOS gör just nu, planen, billaddningen (alla bilar, nivåer och reglage), jämförelsen och vad AXOS har lärt sig om din anläggning. **Du väljer själv vad som syns**: längst ner finns kortet "Anpassa vad som syns" med en strömbrytare per kort och per bilknapp. Allt är på från början. Valen styr vad dashboarden visar, och AXOS planerar och styr likadant oavsett. (Strömbrytarna ligger också på AXOS-enheten under Konfiguration.)

Entitetsnamnen i filen (`sensor.axos_batteriplan` och så vidare) bygger på att enheten heter "AXOS". Har du bytt namn på en entitet ändrar du samma namn i filen. Reglaget "Vilken bil laddas" visas när du har mer än en bil.

### AXOS egna kort

AXOS har egna dashboard-kort som följer med integrationen, så inget behöver installeras från HACS. Färdig dashboard med korten finns i `dashboard/axos-kort.yaml` (fem flikar: LIVE, ENERGI, AXOS, STYRNING och MER, med huset, dagens nyckeltal, historik, AXOS just nu, planen, elpris och nätflöde, jämförelsen, vad AXOS har lärt sig och en meny längst ner). Byt sensornamnen i kortet för huset mot dina egna. Korten läser AXOS sensorer och visar "–" när ett värde saknas.

| Kort | Visar |
|---|---|
| `custom:axos-header-card` | Logga, flikens namn, om AXOS styr eller står i skuggläge, väder och klocka |
| `custom:axos-flow-card` | Sol, hus, batteri och elnät just nu |
| `custom:axos-now-card` | Vad AXOS gör, varför, elpriset och nästa ändring |
| `custom:axos-plan-card` | Planen som tidslista med batteriets nivå efter varje period |
| `custom:axos-chart-card` | Elpris, nätladdning och batterinivå i planen |
| `custom:axos-comparison-card` | Jämförelsen mellan system |
| `custom:axos-learned-card` | Det viktigaste AXOS har lärt sig |
| `custom:axos-nav-card` | Menyn längst ner |
| `custom:axos-kpi-card` | Producerat och förbrukat idag, batteriets nivå och egen solandel |
| `custom:axos-energy-card` | Produktion och förbrukning som staplar: Dag (per timme), Vecka och Månad (per dygn) |
| `custom:axos-soc-card` | Batteriets nivå bakåt i tiden |
| `custom:axos-power-card` | Husets effekt (och solens) de senaste timmarna |
| `custom:axos-feedback-card` | Frågor och idéer: öppnar ett färdigt ärende på GitHub |

Historikkorten läser Home Assistants egen statistik för de sensorer du anger (samma statistik som energipanelen använder). Effekt i W eller kW räknas om till kWh. Egen solandel är den del av husets förbrukning som kom från egen sol (producerat minus sålt).

## Jämförelse med andra system (till exempel EMHASS)

AXOS räknar en gång i minuten vad ditt hus hade kostat med fyra olika batteristyrningar, alla på **samma hus, samma elpris och samma batterimodell**, var och en med ett eget virtuellt batteri:

| System | Vad det gör |
|---|---|
| Utan batteri | Bara solcellerna |
| Self Use | Batteriet täcker husets egen förbrukning (växelriktarens normalläge) |
| AXOS | Följer AXOS plan, med samma regler som styrningen |
| Annat system | Valfritt, t.ex. EMHASS: följer batterieffekten i en sensor du pekar ut |

Resultatet visas i dashboarden (i dag, 7 dagar, 30 dagar och sedan start) och finns som sensorn `sensor.axos_jamforelse`. Kostnaden är köpt el minus såld el plus batteriets slitage, **justerad för hur fullt batteriet är** när perioden slutar. En kWh som ligger kvar värderas till 80 % av snittpriset, så att ett system som sparat ström till senare får rättvis kredit för det.

**Verkligt utfall.** Under systemen visar kortet också vad elen faktiskt kostade enligt elmätaren och batteriet, värderat på samma sätt (samma priser, samma slitage, samma värde för det som ligger kvar i batteriet). Den tävlar inte: den är verklighetens facit för den styrning som faktiskt körs. Styr AXOS ditt batteri bör verkligt utfall och den simulerade AXOS hamna nära varandra. Raden Verkligt utfall kan döpas om under Konfigurera → Jämförelse, till exempel till namnet på den styrning som körs.

**Börja om.** Knappen *Nollställ jämförelse* på AXOS-enheten (eller länken längst ner i jämförelsekortet) rensar jämförelsen så att alla system börjar om från batteriets nivå just nu. Den frågar "Är du säker?" först. Det AXOS har lärt sig (kapacitet, verkningsgrad, effekt) påverkas inte.

**EMHASS hittas av sig självt.** Finns EMHASS i ditt Home Assistant (AXOS letar efter dess batterisensor `sensor.p_batt_forecast`) tas det med i jämförelsen direkt. Vill du jämföra med ett annat system, eller har du döpt om EMHASS sensor: *Inställningar → Enheter och tjänster → AXOS → Konfigurera* och fyll i "Jämförelse: annat system" (sensorn med systemets batterieffekt, ett namn, och om ett positivt värde betyder urladdning, som hos EMHASS). Sensorn får anges i W eller kW.

**Så räknar vi, öppet och rättvist:**
- Det andra systemet följer batterieffekten i sin sensor, det värde en automation skulle läsa. Är värdet gammalt används systemets eget schema (`battery_scheduled_power`) för just den tidpunkten. Finns ingen av dem väntar AXOS på nästa färska värde.
- Det andra systemet räknas de minuter då det har ett färskt värde, och då jämförs **alla system över exakt samma minuter**. Ett uppehåll hos det andra systemet påverkar alltså ingen sida. Kortet visar hur många timmar som räknats.
- Alla system får samma hus, samma elpris och samma batteri (storlek, effekt, verkningsgrad och slitage). Det testas: gör det andra systemet exakt som Self Use får det exakt samma kostnad, och är det bättre än AXOS vinner det i tabellen.
- Lika resultat ger lika placering, och dashboarden skriver "för tidigt för slutsatser" de första dygnen.

**Det här är en simulering.** Den visar vad varje strategi hade gett under samma förutsättningar. Därför går den att jämföra rättvist, även när AXOS står i skuggläge. Raden för ett annat system visar vad dess batteriplan hade gett **om batteriet fått följa den**. Systemet bedöms på batterieffekten det publicerar. Styr det även annat, som värmepump eller bil, räknas den delen för sig.

## Sol

Standard är Forecast.Solar (https://www.home-assistant.io/integrations/forecast_solar/). Under AXOS → Konfigurera kan du i stället välja **Open-Meteo** (https://open-meteo.com/) eller **medel av båda**. Open-Meteo använder samma panelparametrar som Forecast.Solar: lutning, riktning (0 = norr, 90 = öst, 180 = syd, 270 = väst) och toppeffekt i kWp. Lämnar du kWp på 0 läser AXOS värdena ur din Forecast.Solar-inställning, inklusive flera panelgrupper. Växelriktarens maxeffekt kapar prognosen, och förluster (standard 14 %) och paneltemperatur räknas in. Med båda källorna valda fungerar den ena som reserv för den andra. AXOS lär sig sedan hur din anläggning faktiskt producerar jämfört med prognosen, oavsett källa.

Open-Meteo är gratis för icke-kommersiellt bruk och kräver att källan anges: väderdata från Open-Meteo.com (CC BY 4.0).

## Batteriet

Se [Vad AXOS gör](#2-batteriet) för vad planen räknar med. Praktiskt:

- **Fart nära fullt:** batteriet tar mindre effekt när det börjar bli fullt. AXOS mäter hur mycket i två zoner (78–90 % och 90–100 %) och planen räknar med det.
- **Kapacitet:** skriv den användbara kapaciteten från batteriets datablad. Det värdet är måttstocken för batteriets hälsa (100 % = det du skriver). Planen räknar med det tills AXOS har mätt kapaciteten själv (tre mätningar), sedan alltid med det uppmätta.
- **Lägsta och högsta nivå** sätter du i guiden. AXOS håller sig inom dem.
- **Max laddeffekt** kan vara 0 (auto): då börjar AXOS på ett försiktigt värde och provar sig fram till batteriets verkliga tak när AXOS styr. I skuggläge gäller startvärdet.
- **Frys batteriet under vissa timmar** och **Skydda batteriet när bilen laddas** finns under *Konfigurera*.
- **Sensorer:** AXOS letar själv upp batteriets effekt, totalt laddade och urladdade energi och temperatur. Du kan välja dem själv under *Konfigurera*. Med energiräknarna mäter AXOS kapaciteten, och fram till dess gäller det inskrivna värdet.

## Effektavgift: kapa effekttoppar

Har ditt nätbolag en effektavgift, alltså en avgift per kW för månadens högsta timmar, kan AXOS hålla nere topparna. Slå på det i guidens kapitel **Effektavgift** (eller under *Konfigurera*) och fyll i ditt nätbolags regler:

| Inställning | Exempel | Vad det betyder |
| --- | --- | --- |
| Pris per kW och månad | 81,25 kr | Det som står på elnätsfakturan, inklusive moms. |
| Högsäsongsmånader och pris övriga månader | nov–mar, 0 kr | Priset gäller under högsäsong. Övriga månader gäller det andra priset (0 = ingen avgift då). |
| Antal toppar i snittet | 3 | Avgiften räknas på snittet av så många av månadens högsta toppar. |
| Högst en topp per dygn | på | Topparna måste komma från olika dagar. |
| Bara vardagar, timmar | vardagar 07–19 | Bara de här timmarna räknas. Helgdagar behandlas som vardagar, vilket aldrig gör det dyrare. |
| Andel som räknas kl 22–06 | 0,5 | Hos vissa nätbolag räknas natten bara till en del. 1 = hela. |
| Mätperiod | timme | Medeleffekt per timme (vanligast) eller per kvart. |
| Egen maxnivå | 5 kW | Valfritt. Toppar upp till den nivån låter AXOS vara, och batteriet sparas till det som går över. |
| Nätets effekt | sensor | Valfritt. Utan den används summan av effekten per fas (under huvudsäkring och faser). |

**Så tänker AXOS.** Bara en topp som hamnar bland månadens N högsta kostar något. Allt under den lägsta av dem (tröskeln) är gratis. Har en dag redan blivit dyr räknas den bara som en av N, så det lönar sig fortfarande att hålla de andra dagarna nere. AXOS gör tre saker:

1. **Håller koll** på nätets medeleffekt varje timme och sparar månadens toppar, även över omstarter. I början av månaden finns ingen tröskel, så de första topparna räknas fullt ut.
2. **Planerar** så att varje kW över dygnets gräns kostar priset delat med antalet toppar. Planen väger det mot elpriset: batteriet sparas till eftermiddagens topp, och nätladdning och billaddning flyttas till timmar som inte räknas eller hålls under gränsen.
3. **Vaktar i realtid.** Varje minut räknar AXOS ut hur mycket nätet får ta resten av timmen utan att toppen blir högre än planerat. Laddning från nätet sänks, och tar huset ensamt mer än så får batteriet hjälpa till. Huvudsäkringen går alltid före.

Sensorn **AXOS Effekttoppar** visar snittet av månadens toppar, topparna med tid, tröskeln, avgiften hittills, gränsen just nu och planerad topp i dag. Dashboarden har ett eget kort för det, och allt går att ändra under *Konfigurera* om nätbolaget ändrar sina regler. Uppdaterar du från en äldre version visar AXOS en notis en gång om var effektavgiften ställs in.

**Begränsningar.** Utan *Laddström till laddboxen* styrs laddboxen bara med av och på, så en pågående billaddning utanför planen stoppas inte av realtidsvakten. Med laddströmmen på sänks bilens ström när timmens gräns närmar sig. Om flera dagar i samma plan går över tröskeln räknar planen försiktigt. Effektavgiften är provad i simulering och med tester, men inte mot en riktig elnätsfaktura än.

## Säkerhet: vad som händer när något går fel

AXOS är byggt så att ett fel leder till växelriktarens vanliga läge.

- **Skuggläge som standard.** Styrningen börjar när du slår på den.
- **Gammal plan:** blir planen äldre än 20 minuter släpper AXOS växelriktaren till normalläge.
- **Växelriktaren svarar inte:** efter tre fel i rad pausar AXOS styrningen, larmar och släpper växelriktaren till normalläge. Behövs flera försök gör AXOS ett nytt var femte minut tills det lyckas, och tar sedan tillbaka styrningen av sig själv.
- **Växelriktaren gör inte som den blivit tillsagd:** 45 sekunder efter varje skrivning jämför AXOS vad växelriktaren faktiskt står på med vad AXOS skrev (det kostar inga extra skrivningar). Har kommandot inte fastnat visas det som fel, och efter tre rundor i rad släpper AXOS växelriktaren och försöker igen senare. FoxESS Cloud läses tillbaka direkt efter varje ändring.
- **Trasiga mätvärden** ("unavailable", NaN, orimligt stora eller negativa tal) räknas som saknade. AXOS skriver alltid värden inom det växelriktaren tillåter.
- **Morgondagens priser dröjer:** AXOS planerar så långt priserna räcker och förlänger planen när de kommer.
- **Du stänger av styrningen** eller startar om AXOS: växelriktaren släpps till normalläge och en pausad laddbox slås på. Går släppet inte fram, eller ignorerar växelriktaren det, försöker AXOS igen tills det är bekräftat. Var styrningen på före en omstart tar AXOS tillbaka den av sig själv när växelriktaren och planen är klara (upp till 15 minuter).
- **Home Assistant ligger nere:** FoxESS behåller sitt senaste läge tills Home Assistant kommer tillbaka, och då tar AXOS vid igen. I simuleringarna kostar ett sådant avbrott högst 3 kr extra per dygn. Huawei, SolarEdge och SolaX får kommandon med en tidsgräns och går tillbaka av sig själva.
- **Lägsta nivån:** batteriet drar lite ström själv (styrning, värme) som inte går genom växelriktaren. AXOS mäter det och fyller på i tid, och hamnar batteriet ändå under lägsta nivån laddas det upp direkt.
- **Huvudsäkringen:** AXOS följer husets last och sänker batteriets laddning innan säkringen blir överbelastad, och låter batteriet hjälpa huset när ingen laddning ryms. Med ström eller effekt per fas (Konfigurera, AXOS föreslår FoxESS egna sensorer) skyddas varje fas, annars räknar AXOS på husets totala effekt. Skyddet reagerar så fort lasten ändras. En sänkning går alltid direkt till växelriktaren, och laddeffekten avrundas alltid nedåt. Försvinner mätvärdena ligger den senaste gränsen kvar och du får en notis efter en timme. Syns bara en del av faserna, eller inga mätvärden alls vid uppstart, laddar AXOS inte från nätet förrän huset syns. Märken som inte kan styra laddeffekten laddar bara när hela effekten ryms.
- **Batteriet laddar inte trots kommando:** har AXOS beordrat nätladdning i sammanlagt en halvtimme men batterinivån står still, får du en avisering. Vanliga orsaker är att växelriktarens fjärrstyrning eller arbetsläge inte är aktiverat, ett larm i växelriktaren eller ett batteri som är för kallt för att ta emot laddning.
- **Något annat ändrar växelriktaren** (appen, molnet, en automation eller ett annat styrsystem): efter tre ändringar inom en timme skriver AXOS högst var femtonde minut och säger till, så att två system inte slåss om växelriktaren.
- **Sälj till nätet (Feed-in First)** slås på först när växelriktaren bekräftat att batteriets lägsta nivå ligger på nuvarande nivå, så att batteriet inte töms på nätet.
- **Växelriktarens minne:** AXOS skriver bara när något ska ändras, och aldrig samma sak oftare än en gång i minuten. Ett vanligt dygn blir det ungefär 18 skrivningar med FoxESS (4–28 beroende på märke, se [docs/MARKEN.md](docs/MARKEN.md)).
- **Dina egna inställningar** som AXOS ändrar (till exempel urladdningsgräns eller reservnivå hos vissa märken) sparas innan de ändras och ställs tillbaka när styrningen stängs av, även efter en omstart.
- **Rätt växelriktare:** AXOS styr bara entiteter från den valda integrationen och samma enhet. Finns två växelriktare av samma märke vägrar AXOS styra tills du valt en under Konfigurera → Växelriktaren, och en vald växelriktare som försvinner ersätts aldrig av någon annan.
- **Laddboxen och huvudsäkringen** (med *Laddström till laddboxen*): bilen och batteriet delar på samma marginal, räknat per fas, och bilens ström reserveras först. AXOS skiljer på vad den vill, vad den skickat och vad laddboxen bevisat visar. När något är okänt räknar AXOS aldrig med att effekt har frigjorts. Ryms inte bilens minsta ström pausas laddningen, även när planen är gammal, och laddboxen slås på igen först när den står på minsta ström och säkringen räckt i tre minuter. Alla vägar som slår på laddboxen går genom samma kontroll.
- **API-nycklar** sparas i Home Assistants egen konfiguration.

## Testat med

En ärlig lista över vad som är provat. Har du en annan anläggning, hör gärna av dig.

| Växelriktare | Anslutning | Batteri | Vad som är testat |
|---|---|---|---|
| FoxESS | Modbus (`foxess_modbus`) | 15,6 kWh | Batteriet har styrts av AXOS egen optimerare sedan september 2026 (först av föregångaren, av AXOS sedan december 2026). Bekräftat på riktig hårdvara: nätladdning (växelriktaren går till Force Charge med den begärda effekten), spara batteriet (Self Use med lägsta nivå på nuvarande nivå), att planen laddar på de billigaste kvartarna och låter bli när prisskillnaden inte täcker förluster och slitage, att styrningen slår på sig själv efter en omstart, att maxeffektens inlärning klättrar uppåt (7,5 → 7,9 kW första natten), skyddsnätet som laddar upp batteriet när det hamnat under lägsta nivån (från 6 % till 10 %). Nästa att bekräfta: drift över längre tid och säkringsskyddet vid hög last på en fas. |
| FoxESS H3 | FoxESS Cloud | ca 16,6 kWh | Nattladdning och hold med en tidigare version. Den aktuella versionen är inte provad där än. |
| Laddbox (Easee och andra) | Brytare, och valfritt laddström | – | Billaddningen och laddströmmen är provade i simulering och med fristående tester av paus, omstart, ignorerade kommandon och faser. **Inte provade med riktig bil och laddbox än.** |
| Huawei, Sungrow, SolarEdge, GoodWe, SolaX, Deye/Sunsynk, Victron, Enphase, Tesla Powerwall, sonnen, GivEnergy | Respektive integration i Home Assistant | – | Byggda i 3.4.0 efter integrationernas källkod, rättade i 3.4.1 och 3.6.1 efter fristående tester, och testade mot låtsasenheter med 30 slumpade dygn per märke. **Inte provade på en riktig anläggning än.** Se [docs/MARKEN.md](docs/MARKEN.md). |

**Provat i simulering och med låtsasenheter (hela sviten, drygt 1 450 tester, plus en fristående testares sviter som körs mot varje version):** en simulator som kör hela dygn med den riktiga planeraren och styrningen över olika priskurvor (svenska, platta, negativa, spikiga, stigande), olika väder (perfekt, mulet, prognos som slår fel åt båda hållen, helt mörkt), årstider, hus och batterier av olika storlek, avbrott i planeringen, sena morgondagspriser, växelriktare som slutar svara och kommer tillbaka, samt Home Assistant som ligger nere i timmar. En simulering minut för minut har riktig fysik för växelriktare och batteri: omvandlingsförlust, uppstartstid, batterier som bromsar mot fullt (mjukt eller i trappsteg), kyla, brus, batterinivå som släpar eller hoppar, kommandon som når fram flera minuter sent via moln, skrivningar som nekas, batterier som vaknar långsamt, sensorer som fastnar och en växelriktare som tar emot kommandon men aldrig laddar, för tolv påhittade batterier från 5 till 20 kWh. En "kaosapa" ger varje sensor slumpvärden och kontrollerar att Home Assistant alltid får ett ordnat svar och att allt som skrivs håller sig inom tillåtna gränser. Testerna kräver bland annat att ett simulerat vinterdygn med pristoppar sparar mer än 10 kr jämfört med vanlig Self Use. De har också ett golv: dagar då det finns lite eller inget att vinna (till exempel platta priser) får AXOS aldrig bli mer än 1 kr sämre än Self Use när solprognosen stämmer, och även med fel solprognos får det sämsta simulerade dygnet kosta högst 6 kr mer, medan AXOS i snitt ändå ska spara (eller kosta högst en krona). Det är en modell, och riktiga anläggningar kan avvika.

**Lärdom från första riktiga körningen:** växelriktaren tar mer från nätet än batteriet får. AXOS bad om 7,5 kW och batteriet fick 7,14 kW, alltså ungefär 5 % omvandlingsförlust. Simuleringen räknade med samma effekt på båda sidor, så inlärningen av maxeffekt tolkade förlusten som att batteriet hade nått sitt tak, och gränsen började sjunka. Det märktes inom några minuter och rättades i 2.3.5: nu räknar inlärningen med förlusten, lär sig den verkliga förlusten, och testerna innehåller just det fallet. Det är skälet till rådet: börja i skuggläge, och följ den första nätladdningen när du slår på styrningen.

**Lärdom från första laddningen till 100 %:** när ett batteri närmar sig fullt bromsar det laddningen själv, i kyla redan under 90 %. Inlärningen tog inbromsningen för ett tak och sänkte gränsen från 7,9 till 3,9 kW. Nu lär sig AXOS bara under 78 % batterinivå, sänker först när två mätningar i rad visar samma tak, och känner igen inbromsning (effekten sjunker medan nivån stiger). Testerna innehåller den natten och tolv påhittade batterier som beter sig olika.

**Lärdom från första omstarten med säkerhetsuppdatering:** en kapacitetsmätning blev 30,53 kWh för ett 16 kWh-batteri, eftersom energiräknaren hoppade medan Home Assistant startades om. Nu börjar mätfönstret om efter en omstart, och en mätning som avviker mer än 25 % från de tidigare kastas (tre överens i rad följs, så ett gammalt batteri hittas ändå).

**Provas härnäst:** belastningsskyddet mot riktiga fassensorer (det är provat i simulering och med låtsassensorer), andra märken än FoxESS (den generella drivrutinen är testad mot låtsashårdvara), flera batterier eller växelriktare, elpriser utanför Sverige, billaddning med riktig bil och laddbox, samt Open-Meteo och den officiella Nord Pool-integrationen mot de riktiga tjänsterna.

**Det här stöds i dag:** en laddbox och en bil åt gången (flera bilar kan dela laddboxen). Laddboxen styrs med på/av, och valfritt med laddström. Husbatteriet antas vara trefas och ta lika mycket från alla faser. Sverige är provat på riktigt; övriga länder i simulering (se [Länder och priskällor](#länder-och-priskällor)). Solöverskott för bilen bygger på prognosen. Under ett avbrott i Home Assistant behåller växelriktaren sitt senaste läge.

## Billaddning i detalj

AXOS planerar bilens laddning på de billigaste kvartarna så att bilen blir klar i tid, och husbatteriet används till huset.
Det enklaste: ge AXOS bilens batterinivå (sensor) och batteristorlek under Konfigurera. Då räknar AXOS själv. Du väljer ett standardmål ("Bilens standardmål", t.ex. 80 %) och en klar-tid ("Bilen ska vara klar", t.ex. 07:00) som gäller varje dag. Ska bilen en gång vara extra full, t.ex. 100 % till 16:00 i morgon, sätter du "Bilens engångsmål" och "klart senast". Det gäller en gång. Har bilen ingen nivåsensor anger du "Bilen behöver ladda" i kWh för hand.
Är behovet 0 låter AXOS laddboxen vara. Vill du att AXOS också slår laddboxen av och på väljer du laddboxens på/av-brytare under Konfigurera och slår på
"Styr billaddning". Har AXOS slagit av laddningen för att vänta på billigare kvartar slår den alltid på den igen när styrningen släpps, planen blir
gammal eller behovet är uppfyllt. Har du en sensor för laddboxens effekt räknar AXOS ner behovet själv medan bilen laddar.
Laddboxen styrs med på/av, och valfritt med laddström (se nedan).

### Bilen blir alltid laddad (säkerhetsregler)

- AXOS **fördröjer** laddning bara när den är säker på att bilen ändå hinner bli klar. Vid minsta osäkerhet (planen saknas eller är gammal, laddboxen svarar inte, bilens nivå är okänd) släpper AXOS, och laddboxen laddar som den alltid gjort.
- AXOS **låter en pågående laddning fortsätta.** Målet är en miniminivå till klar-tiden. Bilen och laddboxen bestämmer var laddningen slutar. Marginalen (30 min) gäller när AXOS startar. Drar du ur sladden tidigare eller åker senare än planerat fortsätter laddningen som vanligt.
- **Kom hem mitt på dagen med lågt batteri och åk om två timmar?** Räcker tiden precis laddar AXOS direkt. Du kan också slå på **"Ladda bilen direkt"** (släpps automatiskt efter 12 timmar eller när målet är nått).
- **Miniminivå:** "Bilens miniminivå (laddas direkt)" (standard 30 %, 0 = av). Ligger bilens nivå under den laddar AXOS direkt, oavsett pris. Kräver att AXOS ser bilens nivå.
- **Kommer du hem 18:00 när elen är dyr och åker 07:00?** AXOS väntar på billigare kvartar så länge bilen hinner bli klar med god marginal.
- **Status syns alltid:** sensorn "Billaddning" och "Billaddning problem" (på/av) visar t.ex. *BILEN LADDAR INTE*, *INGEN LADDNING PLANERAD AV AXOS* eller *VARNING: BILEN HINNER INTE BLI FULL*, och du får en notis i Home Assistant (med "Pushnotis" valt i Konfigurera även en push till telefonen).
- **Brytaren försvinner under en paus:** blir laddboxens brytare otillgänglig i Home Assistant medan AXOS har pausat laddningen, slår AXOS på den så fort den kommer tillbaka. AXOS larmar (*LADDBOXEN FÖRSVANN UNDER PAUS*) och är försiktigare i 14 dagar efteråt (kräver 3 timmars marginal i stället för 45 minuter). Laddboxens egen app kan alltid starta laddningen.
- **Strömavbrott och Home Assistant som ligger nere:** när AXOS startar igen släpper den en pausad laddning.
- **Inkopplad bil:** med en sensor för laddboxens effekt ser AXOS skillnad på "bilen väntar på billig el" och "bilen är inte ansluten".
- Pushnotis: välj din notifieringstjänst (t.ex. `notify.mobile_app_din_telefon`) under Konfigurera.
- **En laddbox och en bil åt gången.** Flera bilar kan dela laddboxen (se nedan).

### Bilens batterinivå

De flesta bilmärken har en integration i Home Assistant: Tesla (Tesla Fleet, Teslemetry, Tessie), Volvo, Renault och Nissan Leaf, Kia/Hyundai/Genesis (Kia Connect / Hyundai Bluelink), BMW/Mini, Mercedes-Benz, Polestar, Volkswagen-koncernen (We Connect ID) och Ford (FordPass), de flesta via HACS. Sök på ditt märke under *Lägg till integration* och i HACS, och välj sensorn för batterinivå i procent. Hos Kia och Hyundai heter den *EV Battery Level* (*Car Battery Level* är 12 V-batteriet). Bilintegrationerna väntar på sitt första prov med AXOS.

### Hitta laddboxens effektsensor

Öppna *Inställningar > Enheter och tjänster*, klicka på din laddbox och titta under *Sensorer* efter en som visar W eller kW och ändras när bilen laddar. Har laddboxen ingen effektmätning fungerar en smart kontakt med effektmätning mellan vägguttaget och laddboxen.

### Billaddning: dina egna önskemål

Allt nedan ställer du in under AXOS → Konfigurera. Önskemålen är **mjuka**: bilen ska alltid hinna bli klar, så behövs de förbjudna timmarna för att nå målet används de ändå, och AXOS skriver det i bilens status. Bilens miniminivå och "Ladda bilen direkt" går alltid först.

- **Maxpris:** AXOS laddar när hela elpriset (det du betalar, som i planen) ligger på eller under ditt värde i kr/kWh. 0 = ingen gräns.
- **Tidsfönster:** ladda inom ett fönster, till exempel 22:00–06:00. Fönster över midnatt fungerar.
- **Klar-tid på helger:** en annan klar-tid när klar-tiden faller på lördag eller söndag.
- **Extra marginal:** AXOS siktar på att vara klar så här många minuter före klar-tiden (standard 30).
- **Ett sammanhängande block:** AXOS startar laddningen en gång och låter den gå i ett svep, för bilar som helst laddar utan avbrott.
- Mål i procent, klar-tid, miniminivå, engångsmål och "Ladda bilen direkt" finns som egna reglage och fält på AXOS-enheten.

**Husbatteriet är husets.** Planen låter husbatteriet täcka husets egen last, och bilen laddas från nät och sol. Låt "Skydda batteriet när bilen laddas" vara på (standard): då fryser AXOS batteriet även när bilen laddar vid sidan av planen, till exempel med laddboxens egen app. Det kräver att laddboxens effekt syns som en sensor i Home Assistant.

### Flera bilar, solöverskott och extra laddning

- **Flera bilar på en laddbox:** fyll i bil 2–4 (namn, batteri, laddeffekt och nivåsensor). Då finns reglaget "Vilken bil laddas" på AXOS-enheten, och AXOS räknar med den valda bilens batteri, laddeffekt och nivå. Du väljer själv bil när du kopplar in den. Mål, klar-tid och miniminivå är gemensamma.
- **Ladda helst på solöverskott:** AXOS lägger laddningen på kvartar där solen enligt prognosen ger minst ditt värde i kW över efter husets last. Behöver bilen mer tid för att bli klar laddar AXOS även andra kvartar.
- **Stoppa laddningen när bilen nått målet:** AXOS stoppar när den sett bilens nivå ändras under en laddning (så att den vet att sensorn lever), nivån är färsk och målet är nått. Det kräver laddboxens effektsensor och bilens batterinivå. Är något osäkert laddar bilen som vanligt tills den själv är full.
- **Laddström till laddboxen** (valfritt, Konfigurera → Laddström till laddboxen): AXOS ställer in hur många ampere bilen laddar med.
  - **Så styrs strömmen:** den sänks direkt när huvudsäkringen eller timmens effektgräns kräver det, höjs högst en gång i minuten och följer solöverskottet om bilen ska ladda på sol. Aldrig över laddboxens största ström och aldrig under bilens minsta (ofta 6 A).
  - **Ryms inte minsta ström** pausas laddningen. Pausen går före planen, även när planen är gammal. Laddboxen slås på igen först när minsta ström har rymts med marginal i tre minuter och laddboxen visar minsta ström. Saknas mätvärden för säkringen laddar bilen bara med minsta ström.
  - **Batteriet och bilen delar marginalen** under huvudsäkringen, räknat per fas: bilens ström reserveras först (en bil på en fas räknas på den mest belastade fasen) och batteriet laddar med det som blir över.
  - **Bara bekräftat räknas:** budgeten räknar med den ström laddboxen visar, inte den AXOS skickat, och efter en sänkning med den gamla strömmen i två minuter. Ett stopp räknas först när brytaren visar av och bilens effektmätare visar att den slutat ladda (eller brytaren visat av i två minuter). Lyder laddboxen inte skriver AXOS igen, och ignorerar den en sänkning flera gånger pausas laddningen.
  - **Laddboxar:** med Easee används laddboxens dynamiska gräns, som släpper av sig själv efter 15 minuter om AXOS slutar svara. Andra laddboxar: välj talet (number) för laddströmmen. När styrningen stängs av får laddboxen full ström igen.
  - **Status:** provat i simulering och med fristående tester, men ännu inte mot en riktig laddbox.
- **Ladda extra när elen är billig:** tillsammans med "stoppa vid målet". När hela elpriset är under din gräns (0 betyder gratis eller negativ el) laddar AXOS vidare upp till din extra-nivå och pausar igen när priset stiger. Det kan ge några fler av och på under natten.

## Tester, diagnostik och bidrag

| Mapp | Innehåll |
|---|---|
| `custom_components/axos_energy/core/` | Planeraren, prognoser och inlärning som ren Python, fristående från Home Assistant |
| `custom_components/axos_energy/drivers/` | Växelriktardrivrutiner: FoxESS via Modbus, FoxESS Cloud, elva märken till i `brands.py` och generell (via entiteter) |
| `custom_components/axos_energy/` | Integrationen: guide, plansensor, styrning, billaddning, diagnostik |
| `tests/` | Tester: `pip install -r requirements-dev.txt && python -m pytest tests`. Snabbtest (under en minut): `python -m pytest -m "not slow"`. Hela sviten med de långa simuleringarna: `AXOS_FULL=1 python -m pytest tests`. `tests/facit/` har facit för varje test och exakta simuleringssiffror, och `python -m tests.golden check <facit>` jämför mot dem. |
| `tests/stress/` | Fristående stresstester som en utomstående skrivit mot AXOS (riktade fall, slumpade beslut, ett simulerat driftår, märkestester). De körs i vår egen svit, och bara kända och beskrivna begränsningar får underkännas. |
| `docs/` | Arkitektur, [märken](docs/MARKEN.md), [jämförelse med EMHASS](docs/AXOS-vs-EMHASS.md) och hjälp att läsa ut avgifter ur fakturan |

**Frågor och idéer:** kortet *Frågor och idéer* på fliken MER öppnar ett färdigt ärende på GitHub (fråga, idé eller fel) med AXOS-versionen ifylld. Du kan också skapa ett ärende direkt på GitHub.

**Hjälp oss att bli bättre på din anläggning.** AXOS gissar sensorerna, och med andra växelriktare kan gissningen behöva hjälp. Öppna *Inställningar > Enheter & tjänster > AXOS Energy* och klicka på **Ladda ner diagnostikdata**. Filen sparas på din egen dator, och du väljer själv om du bifogar den i ett ärende. Den innehåller bara sensorernas namn, enhet och typ.

Vill du lägga till stöd för en annan växelriktare skriver du en drivrutin i `drivers/` som ärver `Driver` i `drivers/base.py`. Tre funktioner är obligatoriska: ladda från nät, håll nivå och gå tillbaka till normalläge. Sälj solöverskott och begränsad urladdning är valfria. Bidrag och ärenden är välkomna.

## Vår princip om jämförelser

AXOS är gratis och öppen källkod, och det är även EMHASS. Vi respekterar arbetet som ligger bakom det. Vi vill att du ska kunna välja det som är bäst för din ekonomi och din investering. Därför gäller:

- **Ärliga siffror.** Jämförelsen använder riktiga sensorer och samma villkor för alla system, och siffrorna visas som de är. Är ett annat system bättre hos dig visar tabellen det. En skriven jämförelse sida vid sida finns i [docs/AXOS-vs-EMHASS.md](docs/AXOS-vs-EMHASS.md).
- **Allt är öppet.** Räknereglerna står i den här filen och koden finns i `core/comparison.py`. Kortet i dashboarden berättar vilken sensor som används och hur många timmar som räknats.
- **Vi respekterar andras arbete.** EMHASS kan ge samma resultat som AXOS med rätt inställningar. AXOS försöker anpassa sig till ditt hus av sig själv, och det är dina siffror som avgör.
- **Vi jämför med det du har.** Har du ett annat system installerat tar AXOS med det i jämförelsen.

## Licens och ansvar

Copyright © 2026 Joakim Höökvide. AGPL-3.0, se `LICENSE` (versioner till och med 4.0.0 släpptes under GPL-3.0). Den som sprider en egen version, eller låter andra använda en ändrad version över nätet (till exempel som molntjänst), måste dela hela källkoden under samma licens.

AXOS styr din växelriktare. Börja i skuggläge, läs gärna koden, och använd AXOS på eget ansvar. Programmet levereras i befintligt skick, enligt AGPL-3.0.

---

AXOS är gratis och byggt på fritiden. Gillar du det? Allt som kommer in går raka vägen till min tandläkarräkning. 🦷 [Stötta AXOS](https://ko-fi.com/axosenergy)
