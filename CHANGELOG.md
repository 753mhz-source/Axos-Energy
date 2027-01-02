# Ändringslogg

Versionsnummer: **huvudversion.delversion.rättning** (till exempel 2.1.0).

- Första siffran ökar när något ändras så mycket att man kan behöva göra om sin inställning.
- Mittensiffran ökar när det kommer nya funktioner som inte förstör något gammalt.
- Sista siffran ökar för rena felrättningar.

Versionen står på ett enda ställe: `custom_components/axos_energy/manifest.json`. Varje ändring som ges ut får en rad här.

## 4.0.16 (2027-01-02)

### Rättat
- **AXOS släppte styrningen ungefär varannan timme när batteriet hölls still.** När AXOS håller batteriet på en nivå ändras batterinivån inte på timmar, och många integrationer (till exempel FoxESS Modbus) skickar inte om ett oförändrat värde. Efter en och en halv timme trodde AXOS att nivån hade stannat, slutade planera ("batterinivån har inte uppdaterats på länge") och släppte styrningen till nästa kvart. Växelriktarens lägsta nivå skrevs då om två gånger varje gång. Nu räknas batterinivån som stannad först när inget värde från samma integration har rapporterats på en och en halv timme.

## 4.0.15 (2027-01-01)

### Nytt
- **Varje release får en färdig zip-fil (`axos_energy.zip`).** HACS och Home Assistants inbyggda Marketplace installerar från den, och GitHub räknar hur många gånger varje version laddas ner (syns också i HACS). Installationen är densamma för användaren. Utan HACS räcker det att packa upp zip-filen i `config/custom_components/axos_energy`.

## 4.0.14 (2027-01-01)

### Nytt
- **Döp om raden Verkligt utfall.** Raden visar vad elen faktiskt kostade med den styrning som körs, så den kan få den styrningens namn, till exempel Heartbeat eller FoxESS AI. Konfigurera → Jämförelse med ett annat system.

### Rättat
- **Verkligt utfall från före 4.0.13 blev "inte jämförbart".** De dagarna saknar uppgift om hur många timmar verkligt utfall täckte. Nu uppskattas det ur energin: ett dygn där verkligt utfall köpt ungefär lika mycket el som huset utan batteri räknas som helt, medan några minuters värden räknas som en liten del.

## 4.0.13 (2027-01-01)

### Rättat
- **Verkligt utfall jämfördes orättvist när det inte täckte hela perioden.** Det räknas bara när nätets värde är färskt, och först från 4.0.6, medan systemen räknas hela tiden. "Sedan start" kunde därför visa några minuters verkligt utfall mot flera dagars simulering, till exempel "0,35 kr, 550 kr billigare än Self Use". Nu räknar AXOS hur många timmar verkligt utfall täcker. Täcker det inte perioden visas det som "X/Y h · inte jämförbart än", utan jämförelse och utan stapel.

## 4.0.12 (2027-01-01)

### Rättat
- **EMHASS försvann ur jämförelsen efter en omstart.** EMHASS sensorer finns inte förrän EMHASS har publicerat sin plan, och under den tiden försvann raden helt. Nu kommer AXOS ihåg att EMHASS har hittats: raden ligger kvar, och minuterna utan värde räknas inte för EMHASS. Nollställs jämförelsen börjar allt om.
- **Två ord var kvar på svenska i korten:** "batteri" i jämförelsen och "av" i "lär sig: 1 av 5 varv" (nu "1/5").

## 4.0.11 (2027-01-01)

### Rättat
- **De nya notiserna kom bara på svenska.** Ingen kontakt, kontakten är tillbaka, någon annan styr växelriktaren, batteriet laddar inte, AXOS styr inte just nu och Styr batteriet gick inte att slå på följer nu Home Assistants språk som övriga notiser: svenska på svenska, annars engelska.

## 4.0.10 (2027-01-01)

### Rättat
- **"Vilken styrning är billigast?" och "Vad AXOS har lärt sig" var tomma på andra språk än svenska.** Korten letade efter sensorernas svenska namn (`sensor.axos_jamforelse`, `sensor.axos_inlarda_varden`), men Home Assistant ger dem namn på användarens språk, till exempel `sensor.axos_comparison` på engelska. Nu skickar dashboarden med de verkliga namnen, och korten hittar sensorerna själva om de har bytt namn.

## 4.0.9 (2026-12-31)

### Rättat
- **Tappad kontakt märktes inte när sensorerna stod kvar som tillgängliga.** Slutar växelriktarens integration svara kan dess sensorer stå kvar med sina gamla värden, och kom husets effekt från en annan källa visade AXOS REALTID. Nu tittar AXOS på alla värden från integrationen bakom batterinivån (spänning, frekvens, temperatur och så vidare). Har inget av dem rapporterats på tio minuter räknas kontakten som borta, och notisen säger vilken integration det gäller. Ett vilande batteri påverkar inte det, eftersom de andra värdena fortsätter att ändras.

## 4.0.8 (2026-12-30)

### Rättat
- **Falskt larm om ingen kontakt när batteriet vilar.** Ett batteri som står still visar samma nivå och 0 kW i timmar, och många integrationer (till exempel FoxESS Modbus) skickar inte om ett oförändrat värde. 4.0.7 tolkade det som att kontakten var borta. Nu räknas en otillgänglig sensor som tidigare, men värden som bara står still räknas först när alla källor från växelriktaren står still samtidigt.
- **Notisen om ingen kontakt** sa att AXOS slutar styra direkt, vilket inte stämde. Den säger nu vad som faktiskt händer.

## 4.0.7 (2026-12-30)

### Nytt
- **Notiser som säger vad som är fel och var.** Rubriken säger vad det gäller och texten var felet sitter:
  - **Ingen kontakt med …**: en källa AXOS läser (batterinivå, husets effekt, batteriets effekt eller elpriset) har varit otillgänglig eller stått still i fem minuter. Notisen namnger integrationen (till exempel FoxESS - Modbus) och vad som saknas. En ny notis kommer när kontakten är tillbaka. Dashboarden visar **INGEN KONTAKT** i stället för nollor som ser ut som riktiga värden.
  - **Någon annan styr växelriktaren**: säger nu vilken inställning som ändrades (till exempel arbetsläget) och nämner tillverkarens appar och moln som trolig orsak.
  - **Batteriet laddar inte**: kommer redan efter tio minuter om batteriet inte tar emot någon effekt alls, i stället för efter en halvtimme. Gäller också skyddsnätets laddning vid låg nivå, som tidigare inte vaktades.
  - **AXOS styr inte**: när Styr batteriet inte går att slå på står orsaken i en notis och i dashboarden (**STYR INTE**). Kommer styrningen inte igång efter en omstart skickas det också till telefonen.

### Rättat
- **En kvarglömd HEOS blockerade AXOS.** Var HEOS borttagen men posten kvar stod HEOS knapp som otillgänglig för alltid, och AXOS vägrade tyst att styra. Nu räknas bara en HEOS som faktiskt kan köra (påslagen, eller installerad och på väg att starta).

## 4.0.6 (2026-12-28)

### Nytt
- **Verkligt utfall i jämförelsen.** Under systemen visas vad elen faktiskt kostade enligt elmätaren och batteriet, värderat på samma sätt som de simulerade systemen (samma priser, samma slitage, samma värde för det som ligger kvar i batteriet). Den tävlar inte och kan aldrig bli "billigast": den är facit för den styrning som faktiskt körs. Räknas bara när nätets värde är färskt.

### Rättat
- **Menyn i nederkanten blinkade** ovanför grafer som ritas om. Den hade en genomskinlig bakgrund med oskärpa som måste räknas om varje gång grafen under ändrades. Nu har den en täckande bakgrund och ett eget lager.

## 4.0.5 (2026-12-28)

### Förbättrat
- **Förstorade grafer har luppen.** Zoom runt markören (och dubbelklick) fungerar nu också när grafen är förstorad.
- **Förstoringsknappen finns på alla grafer**, även "Elpris, nätflöde & plan", som har egna knappar.
- Lite mer luft mellan luppen och förstoringsknappen.

## 4.0.4 (2026-12-28)

Rättningar efter det oberoende 4.0.1-testet (omgång 30–34). Alla 21 underkända testfall där går nu igenom.

### Nytt
- **Förstora graferna.** Alla grafer i den stora dashboarden har en knapp bredvid luppen som öppnar grafen i stort format ovanpå allt: nästan hela skärmens bredd på en stor skärm, hela skärmen i mobilen. Den uppdateras medan den är öppen och stängs med ✕, Esc eller ett klick utanför. (Önskemål från en användare med 49-tumsskärm.)

### Säkerhet
- **Säkringsskyddet litar bara på en färsk batterimätning med känd riktning.** En laddning som pågår räknas bara tillbaka när mätningen är högst tre minuter gammal och riktningen är bekräftad (laddar, inte laddar ur). En urladdning räknas nu in, eftersom den försvinner när batteriet börjar ladda och strömmen från nätet då ökar. Gammal, orimlig eller oklar mätning ger aldrig extra marginal.
- **En fas som inte syns uppskattas med lasten före solcellerna.** När bara en del av faserna har givare kunde solen på en annan fas dölja att den fas som inte syns redan var hårt lastad. Nu räknas den fasen med hela husets förbrukning före solen, och bara faser som köper ström räknas bort.

### Provladdning
- 0 kW från provladdningens budget är ett riktigt stopp. Förut tolkades det som ett ogiltigt värde, och då återgick AXOS till planens effekt (i testet blev det 1,23 kWh mot en budget på 1 kWh). Batteriet hålls nu på sin nivå resten av blocket.
- En effekt under växelriktarens minsta effekt skickas aldrig (FoxESS svarade med fel på 0,4, 0,1 och 0,05 kW).
- Vill en ny plan ladda med mer än provvärdet räknas budgeten av med det som faktiskt begärs.

### Planen
- Effektavgiften kan inte längre få planen att låta bli att täcka husets förbrukning eller bilens behov. Straffen för underskott väger nu alltid tyngre än både elpriset och effektavgiften, i alla valutor.

### Billaddning
- Laddboxen pausas bara efter en plan som är giltig just nu: inte gjord i framtiden, i Home Assistants valuta, och med beslutet för den kvart som pågår (inte planens första kvart). Annars släpps laddboxen.

### Ur den äldre testbanken
- Provladdning och effektinlärning följer den kvart som pågår just nu, samma som styrningen (förut kunde de läsa planens första kvart, som redan passerat).
- En plan som styrningen inte skulle följa (för gammal, från framtiden, i en annan valuta) kan inte starta eller fortsätta en provladdning. Förut kunde dygnets enda försök gå åt utan att något laddades.
- En provladdning som startar sparas direkt, så att en omstart samma dygn inte ger en till.
- Byts batteriets effektsensor mot en med omvänt tecken lär sig AXOS om efter lika många motsägande mätfönster som tecknet hade röster, inte från noll.
- Planen märks med valutan som gällde när den började räknas, inte när den blev klar (ett valutabyte under tiden gav fel märkning).
- Priser: en sluttid som finns men inte går att läsa ger ingen kvart (förut antogs 15 minuter). Samma kvart flera gånger med olika pris i en egen prissensor ger det högsta priset, oavsett ordning. Ett tvetydigt valutatecken (kr, $, øre, c) utan valuta-attribut godtas bara om Home Assistants valuta är en av dem som tecknet kan betyda.
- Priskällor: Amber använder bara säljpriset från samma Amber-enhet (och det lägsta om samma kvart finns flera gånger). Octopus vägrar en vald gasmätare även om den bytt namn (enligt dess fasta id), och räknar också en importmätare som bara syns i morgondagens priser. EPEX Spot: en rad som säger sin valuta i nyckeln (price_eur_per_kwh) gäller före sensorns visade enhet. Guiden väljer inte en prissensor vars enhet och valuta-attribut säger olika valutor.
- Spotpriserna som fyller i dygnets passerade kvartar märks med valuta och används inte efter ett valutabyte.
- Valutabyte i inställningarna: effektavgiftens pris räknas som bekräftat när det sparas på sin egen sida, och ett gammalt belopp i en avstängd effektavgift låser inte längre bytet (det nollställs i stället, så att det aldrig tyst gäller i den nya valutan om effektavgiften slås på senare).
- Provladdningens "en per dygn" gäller dygnet i Home Assistants tidszon, inte datorns.
- FoxESS Modbus: ett släpp räknas inte längre som misslyckat för att växelriktaren inte visat en tidigare skriven laddeffekt (den spelar ingen roll i Self Use). Förut kunde släppet försökas om var femte minut och stoppa en omladdning av AXOS. Hittades av ett test som bara gick fel när planen råkade ladda från nätet när testet kördes.
- Försäljning (Feed-in First): varje höjning av lägsta nivån skrivs, även under en procentenhet, så att batteriet aldrig säljs ut en bit under nuvarande nivå.
- Effektavgiftens vakt använder samma färska batterimätning med riktning som säkringsskyddet (en urladdning räknas in i husets köp).
- Jämförelsen: saknas det andra systemets värde en stund följer dess batteri Self Use i stället för att stå still (det gav en orättvis fördel efteråt). Minuterna räknas inte i den parade jämförelsen.

### Klockan
- Ställs klockan bakåt (inte sommartid, som fungerade redan förut) räknas redan räknad energi aldrig igen. En kort återgång över ett månadsskifte skriver inte över förra månaden, effekttoppar försvinner inte, och bilens laddbehov ökar inte.
- En sparad tid utan tidszon i laddzonerna stoppar inte längre inlärningen.

## 4.0.3 (2026-12-28)

### Rättat
- I den stora dashboarden gick det inte att nollställa jämförelsen genom att hålla inne på kortet, varken i mobilen eller på datorn. Kortet har nu i stället en länk längst ner, **↺ Nollställ jämförelsen**, som visar "Är du säker?" med **Avbryt** och **Ja, nollställ** direkt i kortet, precis som det vanliga jämförelsekortet.

## 4.0.2 (2026-12-28)

### Nytt
- **Nollställ jämförelse.** En ny knapp på AXOS-enheten rensar jämförelsen så att alla system börjar om från batteriets nivå just nu. Jämförelsekortet har en länk längst ner som frågar "Är du säker?" först, på alla 63 språk. Det AXOS har lärt sig påverkas inte.

### Ändrat
- Den stora dashboarden hade två nästan likadana jämförelsekort. Kortet "AXOS · jämförelse" är borttaget, eftersom perioden *Från start* i det andra kortet visar samma sak. Kortet som är kvar visar nu alla fyra system, även *Utan batteri*.

## 4.0.1 (2026-12-28)

- **Licensen byts till AGPL-3.0.** Den är som GPL-3.0, men gäller också den som kör en ändrad AXOS som tjänst över nätet: de måste då erbjuda användarna källkoden. För dig som kör AXOS i din egen Home Assistant ändras ingenting. Versioner till och med 4.0.0 är fortfarande GPL-3.0.

## 4.0.0 (2026-12-27)

Rättningar efter extremtestet av 3.9.0 och första steget mot andra länder. Det nya testet hade 640 fall: 511 godkända och 128 underkända på 3.9.0.

**Säkerhet**
- **Laddboxen:** allt påslag går genom samma spärr (säkringen med mera), även när en sen paus ska ångras. Ägarskapet ligger kvar tills laddboxen bevisligen är på igen. En paus som är på väg när styrningen stängs av släpps först när den kommit fram. En obekräftad paus följer med över en omstart.
- **Säkringen först:** ryms ingen nätladdning stoppas den direkt. Det gäller innan laddbox och effektavgift hinner svara, och även när batterinivån saknas.
- **Fas som saknas:** i värsta fall räknas resten av husets ström som om den låg på den fas som inte syns. Husets effekt som inte rapporterats på en halvtimme används inte i säkringsskyddet. Fasströmmar i mA räknas om, och tider i framtiden godtas inte.
- **Batterinivån:** en batterinivå i kWh tas aldrig för procent (inget skyddsnät på fel värde).
- **Drivrutinerna:** effekten avrundas nedåt mot registrets steg och största värde. Även små sänkningar skrivs. Rapporten visar den effekt som faktiskt skrevs. SolaX och Sungrow laddar inte hellre än att gå över taket, eller när registret är i procent. Deye ställer tillbaka programmens egna värden och glömmer ett program först när det syns tillbakaställt. FoxESS glömmer inte originalströmmen på ett eko.
- **Laddströmmen:** en sänkning som kastade fel räknas som möjligen gjord och ställs tillbaka. En ignorerad återställning försöks igen. Ett avbrutet laddboxstopp behåller ägarskapet. Trasiga värden (NaN, noll faser) ger ingen ström.
- **Avinstallationen** väntar på en laddbox som inte är släppt.

**Priser**
- **Prisdygnet** är komplett först när varje kvart finns (92, 96 eller 100 kvartar). Nya svar läggs ihop med det som redan finns. Fel datum och dubbletter tas inte för kompletta. Området tas från sensorns unika id.
- **Nya priskällor:** Tibber, Energi Data Service, EPEX Spot, ENTSO-E, EnergyZero, easyEnergy, Frank Energie, OMIE, PVPC, Octopus Energy och Amber Electric, utöver Nord Pool. Se README.
- Källor med elhandlarens hela pris (Octopus, Amber) får inga avgifter pålagda, och säljpriset tas från källans exportserie.
- Är priskällans valuta inte Home Assistants planerar AXOS inte och säger varför.

**Automatiskt ur Home Assistant**
- Land, valuta, tidszon och elområde (ur hemmets position) läses av. Det ger förslag till priskälla, moms och avgifter.
- Valutan följer Home Assistant i prissensorn, formulären och dashboarden (€ och ct, £ och p med flera).

**Rättningar efter extremtestet av 4.0.0** (97 nya fall för priskällor, valutor och prisflödet; alla godkända efter rättningarna)
- **Rätt konto och område:** Tibber väljer bara ett hem vars namn står som hela ord i sensorns namn, annars inget. Octopus tar exportpriset bara från samma konto, aldrig från gas. EnergyZero och easyEnergy väljer el före gas. En priskälla för hemmets område går före en för ett annat område eller en annan valuta, och registrets unika id går före ett omdöpt namn.
- **Officiella OMIE** (tjänsten `omie.get_prices_for_date`) stöds.
- **Prisernas innehåll:** Nord Pool (HACS) utan moms får AXOS moms. Okända eller trasiga enheter vägras. Felaktiga intervall (inverterade, inte hela kvartar) vägras. Köp- och säljpris paras ihop på exakt tidpunkt. En okänd prissensor med en annan valuta än Home Assistants vägras.
- **Nord Pool (officiell):** ett dygn är komplett först med en obruten följd av alla kvartar. Ett grövre svar (timme) skriver aldrig över kända kvartar.
- **Valutan överallt:** kostnadssensorerna (nätkostnad, exportintäkt, snittpris) har Home Assistants valuta. Byts valutan nollas sparade belopp i stället för att blandas. Standardslitaget (0,25 kr/kWh) och elbilens undvik-straff räknas i hemmets valuta. Rimlighetsgränsen för avgifter följer valutan.
- **Energiskatten:** föreslås bara i ett svenskt hem som räknar i kronor. Norra Sverige får den nedsatta nivån, gränsområdet en påminnelse. Avgiftssidan säger vad förslaget bygger på. Varje januari kommer en notis om att kontrollera skatt och avgifter.
- Trasiga koordinater ger inget elområde.

**Rättningar efter fjärde omtestet av 4.0.0** (efter testarens sammanfattning; de nya testfallen fanns inte med i paketet)
- **Maxeffekten lärs inte av ett tak:** sänks laddningen av effektavgiften, eller skickades mindre till växelriktaren än inlärningen bad om, lärs ingenting. Förut kunde ett batteri på 6 kW som effektavgiften höll på 3 kW läras in som ett 3 kW-batteri.
- **Provladdningens budget gäller hela laddblocket:** provet plus resten av blocket begär aldrig mer energi än planen före nästa omplanering. Efter provet laddar AXOS med planens effekt tills blockets budget är slut, sedan inte alls tills nästa plan. Nästa steg räknas med det längsta styrintervallet hittills.
- **Valutabyte:** en plan räknad i den gamla valutan styr inte batteriet (styrningen håller, som vid en för gammal plan), och dess priser används inte i jämförelsen.
- **Kapaciteten:** ihoplagda små fönster glöms när energiräknaren nollställs.

**Rättningar efter tredje omtestet av 4.0.0** (59 nya fall; 57 godkända, de två övriga förklaras nedan)
- **Provladdningens energibudget:** budgeten är bara den nätladdning planen har kvar, från resten av kvarten som pågår till och med blockets följande kvartar. Passerad tid räknas inte. Varje minut räknas det av som faktiskt begärts, även när provvärdet höjs under provet, och provet fortsätter bara om nästa minut ryms. Provet avbryts direkt över 65 %, vid okänd batterinivå och när planen slutar nätladda eller budgeten tar slut. Dagens provladdning sparas, så en omstart ger inget nytt prov samma dygn.
- **Nattlåset** följer Home Assistants tidszon, inte datorns.
- **Valutabyte:** avgifterna byter valuta först när varje sparat belopp (köp, sälj, slitage, effektavgift) har sparats i den nya valutan. Ett orört belopp blir aldrig tyst euro. Varje plan märks med sin valuta: efter ett byte bokförs ingen kostnad från en plan eller prishistorik i den gamla valutan, men energin räknas. Jämförelsen börjar om i samma minut som valutan byts.
- **Prisdata:** en sluttid som inte går att läsa, eller ett intervall som inte är hela kvartar mellan 15 minuter och ett dygn, vägras i alla källor (generisk sensor, EPEX, officiell Nord Pool). Valuta i enheten och i attributet kontrolleras gemensamt för alla källor: en konflikt vägras, och saknas enheten gäller attributet. Nord Pool (HACS) med bara visningsenhet (t.ex. EUR/MWh) räknas om. Förslaget vid installationen ser valutan även när den bara står i enheten. Octopus-konton med flera importmätare får inget exportpris.
- **Kapaciteten:** mindre fönster (minst 20 procentenheter) i samma riktning läggs ihop till 30, så att även ett batteri som bara går mellan 40 och 60 % blir uppmätt. Ett ensamt 29-fönster ger fortfarande ingen mätning.
- Ej godkänt med avsikt: (1) testet för "en provladdning per dygn" bygger en ny inlärare utan att läsa tillbaka sparat tillstånd. AXOS sparar och läser numera dagen (`power_probe_day`). (2) Testet för "gammal plan efter valutabyte" använder en plan utan valutamärkning. Sådana planer finns bara från före rättningen, och alla nya planer märks. En omärkt plan godtas, eftersom ett annat test kräver det.

**Rättningar efter andra omtestet av 4.0.0** (46 nya fall; alla godkända efter rättningarna)
- **Lastprognosen och klockslag:** priskällornas tider skrivs i hemmets lokala tid, och planen gör om alla tider (priser, förbrukningshistorik, solmätningar) till Home Assistants tidszon innan något läser klockslag eller veckodag. Förut kunde en källa i UTC flytta husets dygnsmönster några timmar.
- **Valutan hela vägen:** gränserna för slitage, avgifter och effektavgift följer hemmets valuta, i formulär, kontroller och plan. Standardslitaget kapas inte längre. Effektavgiften visas i hemmets valuta per kW.
- **Valutabyte under drift:** dagens och månadens belopp nollas i samma minut som Home Assistant byter valuta. En sparfil från före 4.0 räknas som kronor. En ogiltig valutakod ändrar ingenting. Jämförelsen med andra system börjar om vid valutabyte.
- **Avgifterna har en valuta:** de sparas med valutan de skrevs in i, och före 4.0 var det kronor. Byter Home Assistant valuta planerar AXOS inte förrän avgifterna kontrollerats och sparats om, och säger det.
- **En gemensam enhetstolkning för alla priser:** p/kWh, ct/kWh, EUR/Wh och EUR/MWh räknas om rätt även för okända prissensorer. V, okänd valuta och en enhet som säger emot valuta-attributet vägras, även för Nord Pool (HACS).
- **Rätt källa och mätare:** fel valuta förlorar mot rätt valuta i samma område, och registrets stabila id går före attribut och namn. Gas syns i registret även efter omdöpning. Flera exportmätare på samma Octopus-konto ger inget exportpris i stället för ett gissat. Vid dubbla exportpriser används det lägre. Två Tibber-hem med samma namn vägras. En uttryckligen spansk OMIE-sensor hämtar spanska priser även i ett portugisiskt hem.
- **Nord Pool (officiell):** ett dygn är komplett bara om varje kvart finns på exakt rätt tid, alltså från midnatt. En förskjuten följd räknas inte och hämtas om. Bakvända intervall vägras.

**Inlärning och data**
- **Provladdning för maxeffekten:** planen vill sällan ha full effekt en vinter med jämna priser, och då lärde sig AXOS aldrig taket. Nu laddar AXOS högst en halvtimme per dygn, i början av en planerad nätladdning och under 65 %, med provvärdet. Den köper aldrig mer än planen ändå ville köpa i blocket. Säkring och effektavgift gäller som vanligt.
- **Kapaciteten:** ett mätfönster kräver nu 30 procentenheter (förut 20). Batterinivån är ofta hela procent, så de enskilda mätningarna sprider sig mindre. Planen använder som förut medianen.
- Dashboarden skriver "13 mätningar" i stället för "13 av 3 mätningar som krävs".
- Två kompletta par energiräknare, eller sensorer från olika enheter, gissas inte ihop.
- Enheter kontrolleras: W är ingen energiräknare och kWh ingen effekt. MW räknas om.
- Sparade värden begränsas (röster, egen förbrukning, energi, toppar per dygn).
- Upprepade anrop i samma ögonblick räknas en gång (laddzoner, lastprognos, installationskoll).
- Solprognosens ytor summeras per verkligt ögonblick, även med olika tidssteg, och trasiga värden hoppas över.
- Installationskollen ser midnattssol och klarar tider utan tidszon.

**Planen**
- Straffen följer prisernas storlek, så att valutor med stora tal ger samma plan.
- Strypning av solel syns i planen. Dubbla kvartar vägras.

## 3.9.0 (2026-12-27, ej släppt)

Rättningar efter ett fristående extremtest (489 fall: 319 godkända, 170 underkända på 3.8.2). Efter rättningarna kördes de berörda delarna av testet om var för sig (inte hela paketet på en gång). Det som återstår står längst ner.

**Säkerhet**
- **Laddboxen:** AXOS sparar att den pausar laddningen innan pausen skickas. Startar Home Assistant om mitt i, eller stängs styrningen av medan pausen skickas, slås laddningen på igen. En paus som laddboxen aldrig visade räknas inte som AXOS: slår du av laddboxen själv rör AXOS den inte. En trasig sparfil stoppar inte längre elbilsstyrningen.
- **Laddströmmen:** en sänkning som pågår när styrningen stängs av ställs tillbaka. Två sänkningar tätt efter varandra reserverar båda de tidigare strömmarna i två minuter.
- **Växelriktarens minsta effekt:** ligger planens laddning under det växelriktaren klarar avrundas den aldrig uppåt. Laddningen avstår i stället. Hålls batteriet inte på rätt nivå (golvet går inte att sätta) syns det i rapporten.
- **Huvudsäkringen:** fasströmmar som inte uppdaterats på en halvtimme används inte. Saknas husets mätning längre än tio minuter laddar AXOS inte från nätet förrän den syns igen. Med bara en del av faserna gäller det minsta av fasernas och husets utrymme. Ett ogiltigt säkringsvärde ger ingen nätladdning. Skyddsnätet vid låg nivå följer säkringen.
- **Avstängning:** urladdningsgränsen och läget släpps innan något sparas. Går släppet inte igenom stannar AXOS kvar, med en notis, och försöker igen.
- **Elbilsskyddet:** urladdningsgränsen ligger kvar medan bilen laddar, även när planen är gammal. Ändras huslasten skickas den nya gränsen. Utan husförbrukning utöver bilen tillåts ingen urladdning (0 A).
- **Lägsta nivån:** planen laddar aldrig ur batteriet under lägsta nivån med flit, hur dyrt elen än är.

**Priser och mätningar**
- **Nord Pool (officiella integrationen):** ett tomt eller ofullständigt dygn hämtas om var femtonde minut tills det är komplett. Priserna minns per område och valuta. En trasig rad hoppas över. Området hittas även när sensorn har bytt namn. Valutan följer Home Assistant.
- **Enheter:** MW räknas om rätt, en energiräknare (kWh) tas inte för en effekt och en batterinivå i kWh tas inte för procent. Priser i öre/kWh delas med 100. Husets effekt som inte rapporterats på en och en halv timme räknas som stoppad.
- **Inställningar:** NaN, tal skrivna som text och moms 0 hanteras. Antalet toppar måste vara ett heltal.

**Energiräkning och jämförelse**
- Ett intervall som slutar exakt på ett kvartsskifte kostar förra kvartens pris. Var det priset okänt räknas intervallet som okänt, inte till det nya priset. Ett NaN-pris räknas som okänt. Månaden visar hur stor del av köpet som hade känt pris.
- Saknas planen används kvartens kända pris ändå.
- Jämförelsen använder kvarten som faktiskt gäller och förra kvartens pris vid skiftet. En minut räknas till det dygn den förflöt i, och sommartidsskiftet ger rätt tid. Saknar solsensorn värde räknas minuten inte. En vald dag visar samma siffror som "Idag", med det andra systemet.
- Ett orimligt solvärde (över 150 kW) gör att nätet inte räknas ut ur balansen.

**Inlärning och sparat**
- En sparfil med fel form (listor, NaN, negativa eller orimliga värden) får inte längre starten att krascha. Den delen lärs om.
- Batteriets tecken fortsätter att kontrolleras. En sensor som byts mot en med omvänt tecken rättas.
- Laddeffekt lärs inte av en urladdning. Laddzonerna gäller i 14 dagar, även efter en omstart.
- Egen förbrukning i vila lärs utan energiräknare. Ett glapp i mätningen räknas inte som vila, och mätningar äldre än 30 dagar visas inte.
- Sensorer som hör till två olika växelriktare paras inte ihop.

**Planen**
- Dubbla priskvartar kortar inte planen. Saknas priset för kvarten som pågår vägrar planen i stället för att börja senare.
- Nattlåset följer hemmets tidszon. Försäljning begränsas av säkringen.
- Underskott som inget täcker syns i planen.
- Laddning när huset köper el räknas som nätladdning även när bilen laddar.
- Elbilens laddblock väljs i verklig tidsordning, även när klockan ställs tillbaka. En kvart som redan börjat räknas bara med den tid som är kvar.

**Dashboarden**
- **Menyn blinkade** när sidan laddades om (dra nedåt för att uppdatera). Den visas nu först när den har fått sin plats.
- Korten hittar planen och styrningen även om sensorerna har bytt namn.
- Trasiga prisrader stoppar inte diagrammen. Historiken för ett dygn med tidsomställning blir 23 eller 25 timmar.
- En effekt som saknas visas som "–", inte 0. Planen visar effektintervallet när laddeffekten varierar.

**Kvar (medvetna val eller utanför vad AXOS kan veta)**
- Tester från olika omgångar säger emot varandra i två fall. Ett intervall som slutar på ett kvartsskifte kostar nu förra kvartens pris (inte det nya). Egen förbrukning lärs inte över fyra timmars glapp.
- Planen räknar med ett glidande laddtak, en topp per dag i effekttaxan och laddboxar utan lägsta ström. Det är förenklingar.
- En separat mätt laddbox kan inte skiljas från en som ingår i husets mätning utan en inställning.
- En batterinivå som inte uppdaterats på dagar används fortfarande, eftersom en parkerad bil eller ett vilande batteri kan ha samma nivå länge.
- Moln- och märkesgränser som tidigare (FoxESS-molnet kan inte styra effekten, och vissa märken bekräftar inte sina lägen).

## 3.8.3 (2026-12-27)

- **Dashboarden i mobilappen:** korten visade "Konfigurationsfel" i Home Assistant-appen (i datorn fungerade de). Appen hade en sparad sida som inte laddade de nya dashboardkorten. Nu laddas de också från AXOS vanliga kort, så de finns även med en gammal sparad sida.

## 3.8.2 (2026-12-27)

- **Elpriset visar hela dygnet direkt.** Diagrammen med elpriset började vid den kvart då AXOS startade (efter en uppdatering eller omstart syntes inget före "nu"). Nu fylls dygnets tidigare kvartar i med samma fulla köppris (spotpris och dina avgifter) som planen räknar med.

## 3.8.1 (2026-12-27)

Rättningar efter ett fristående test av energiräkningen och dashboarden (24 nya tester: 12 godkända före, 24 efter) och de fyra kvarvarande fynden om inlärning (13 tester: 9 före, 13 efter).

- **Energin delas vid midnatt och vid kvartsskiften.** En mätning som går över midnatt delas mellan dygnen (och månaderna), och delen före ett kvartsskifte kostar det pris som gällde då.
- **Snittpriset sänks inte av köp utan känt pris.** Snittpriset räknas bara på el som köptes medan priset var känt, och AXOS vet hur stor del det gäller.
- **Mätfel bokförs inte.** En effekt över 150 kW (samma gräns som AXOS övriga mätningar) räknas inte som energi.
- **Nätet gissas inte när solsensorn saknar värde.** Utan egen nätmätare räknas nätet ur balansen bara när solen går att läsa.
- **En nätmätare som visar köp används direkt.** Visar den inställda mätaren köp gäller det, även innan den någon gång visat försäljning.
- **Batteriets tecken används först efter tre samstämmiga observationer**, och varje observation kräver tio minuters sammanhängande mätning (inte två mätningar med ett glapp emellan).
- **Den valda växelriktaren används för laddning/urladdning och köp/sälj-sensorerna.** Finns flera växelriktare och ingen är vald gissar AXOS inte.
- **Dashboarden följer omdöpta entiteter överallt**, även billaddningens reglage och strömbrytarna för vad som syns (26 namn var inskrivna förut).
- **zh-TW och zh-HK** ger traditionell kinesiska, **zh-CN** förenklad.
- **En vald dag och Idag visar samma kostnad** för samma dygn: dagarna justeras för batteriets nivå på samma sätt som perioderna.
- **Inlärning:** nollor medan batteriet inte laddade alls lärs inte in som att batteriet bromsar, och gamla mätningar av laddfarten försvinner efter 14 dagar även när inga nya kommer.
- **Laddströmmen:** flera sänkningar i rad behåller den första, högre strömmen i budgeten i två minuter, och den första sänkningen utan återläsning (Easee) räknar med laddboxens största ström.

## 3.8.0 (2026-12-27)

- **Dashboarden behöver inget från HACS längre.** AXOS har egna kort som ritar exakt samma dashboard: `axos-tile-card` (rutorna), `axos-graph-card` (diagrammen) och `axos-style-card` (ramen på Home Assistants egna kort). button-card, apexcharts-card och card-mod behövs inte. Har du dem installerade gör det inget.
- Kontrollerat i en riktig Home Assistant med samma data: skärmbilder av den gamla och den nya dashboarden jämfördes bild för bild, alla flikar och perioder, i mobil- och datorbredd. Bara klockan och de rörliga flödena skiljde (bilderna togs en minut isär). Tryck på flikar, menyn och zoomknappen gör samma sak.
- Diagrammen ritas med ApexCharts 3.50.0 (MIT-licens), samma motor som apexcharts-card 2.1 använder. Den följer med integrationen och laddas först när ett diagram visas. Licenstexterna finns i `frontend/vendor/`.
- Notisen om att dashboarden behöver tillägg tas bort.

## 3.7.0 (2026-12-27)

- **Fullständig dashboard i sidomenyn.** Med **button-card**, **apexcharts-card** och **card-mod** från HACS får du den stora dashboarden: fem flikar (Live, Energi, Strategi, Styrning och Mer), flytande meny längst ner, elpris med planen, batteri, ekonomi per dag, vecka, månad, 3, 6 och 12 månader och från start, strategijämförelse, väder och månadssammanfattning. Saknas något av korten används den enkla dashboarden med AXOS egna kort, och en notis talar om vilka kort som behövs.
- **Nya sensorer som AXOS räknar ut själv:** soleffekt, husets effekt, laddboxens effekt, batteriets och nätets effekt (och uppdelat på laddar/laddar ur och köper/säljer), dagens solproduktion, förbrukning, köpt, sålt, laddat, urladdat och egen solel (kWh), nätkostnad och exportintäkt idag och denna månad, snittpris idag, elpris med alla kända priser, och en månadssammanfattning. Batteriets tecken lärs in från hur batterinivån ändras. FoxESS-sensorer för laddning/urladdning och köp/försäljning hittas automatiskt.
- **Väljare för dashboarden:** Period (Idag, Igår, Datum, Vecka, Månad, 3 mån, 6 mån, 1 år, Från start), Flik och Datum.
- **Jämförelsen** har nu också igår, 90, 180 och 365 dagar, och sparar de senaste 31 dagarna per system.
- **Alla språk som Home Assistant har (64).** Korten och dashboarden följer språket i Home Assistant-profilen, med datum och tal på språkets sätt. Flaggan växlar mellan ditt språk och engelska. Har du engelska i Home Assistant blir det andra språket ditt lands språk, om det finns. Rubriker, knappar, statusord och nyckeltal är översatta till alla språk. Längre förklaringar finns på svenska och engelska (engelska på övriga språk). Guiden och Konfigurera finns fortfarande på svenska och engelska. Översättningarna är gjorda med AI och inte granskade av personer som har språken som modersmål.
- Med i versionen: korten blir högst 760 pixlar breda på datorskärm (3.6.7).

## 3.6.7 (2026-12-27)

- **Korten på datorskärm:** AXOS-korten blir högst 760 pixlar breda och centreras. Förut drogs de ut över hela skärmen i dashboardens helsidesvyer, så diagrammen blev väldigt höga och texten i dem jättestor. I mobilen ser allt ut som förut.

## 3.6.6 (2026-12-27)

Rättningar efter ett fristående test av gamla planer och fördröjd återkoppling (5 nya tester: 2 godkända före, 5 efter).

- **Säkringsskyddet gäller alltid, även utan giltig plan.** Laddar bilen på egen hand (gammal plan, eller AXOS har släppt laddboxen) och minsta ström inte längre ryms, pausar AXOS laddningen. Förut sänktes den bara till minsta ström.
- **Det Home Assistant visar räknas inte som bevis på att laddboxen redan följt.** Efter en sänkning reserveras den tidigare strömmen i budgeten i två minuter, tills husets mätning hunnit visa den nya. Ett stopp räknas som bekräftat först när brytaren visar av och antingen bilens effektmätare visar att den inte laddar, eller brytaren har visat av i två minuter.
- **FoxESS:** ett golv från ett hålläge som växelriktaren aldrig visade hängde kvar som obekräftat efter ett släpp när lägsta nivån redan stod rätt. Släppet kunde då se ut att aldrig bli klart (hittat av ett av våra egna tester, som bara slog fel vid vissa klockslag). Ett eko av samma skrivning räknas fortfarande aldrig som bekräftelse.

## 3.6.5 (2026-12-27)

Rättningar efter ett fristående test av bekräftelser och laddning på egen hand (6 nya tester: 1 godkänt före, 6 efter).

- **Ett gemensamt säkerhetslager för påslag.** Varje väg som slår på laddboxen (planen, när AXOS släpper laddboxen, stopp vid målet, extra laddning vid billig el, avstängd styrning) går genom samma kontroll: ingen säkringspaus får pågå, och laddboxen ska visa minsta ström. Förut kunde extra laddningen slå på laddboxen förbi kontrollen.
- **Bilens ström reserveras tills stoppet är bekräftat**, även under en säkringspaus som laddboxen inte lytt. Batteriet börjar inte ladda från nätet på bilens marginal.
- **Laddar bilen på egen hand** (planen är gammal eller AXOS har släppt laddboxen) räknas den som laddande tills brytaren visar av, även om mätaren visar 0 kW den första minuten. Strömmen hålls inom säkringen.
- **Ett ogiltigt värde från laddboxen** (NaN, oändligt eller negativt) räknas som okänt: då räknar budgeten med laddboxens största ström.

## 3.6.4 (2026-12-27)

Rättningar efter ett fristående test av övergångar där laddboxen inte gör som AXOS säger (6 nya tester: 0 godkända före, 6 efter). Grundregeln nu: AXOS skiljer på vad den vill, vad den skickat och vad laddboxen bevisat visar. När det är okänt räknar AXOS aldrig med att någon effekt har frigjorts.

- **Budgeten räknar med strömmen laddboxen visar**, inte den AXOS skickat. Visar laddboxen mer gäller det. Går den inte att läsa räknas laddboxens största ström. Ignorerar laddboxen en sänkning flera gånger och visar mer än som ryms pausas laddningen.
- **Ett stopp räknas som klart först när brytaren visar av och mätaren inte visar laddning.** Är brytaren på, okänd eller otillgänglig hålls strömmen nere och bilens del reserveras innan batteriet får laddas.
- **Innan AXOS slår på laddboxen igen** (efter en prispaus, en säkringspaus eller när laddboxen släpps) ska minsta ström vara inskriven och synas i laddboxen. Annars väntar påslaget och minsta ström skrivs igen.
- **Pausen räknas i ampere på den mest belastade fasen.** En bil på en fas får inte räkna med marginalen på de andra två, och pausen släpps först med 1 A marginal i tre minuter.
- **Efter en omstart** startar AXOS en säkringspaus direkt om AXOS äger en avslagen laddbox och minsta ström inte ryms, även om planen är gammal. Laddboxen slås aldrig på och av igen.

## 3.6.3 (2026-12-27)

Rättningar efter ett fristående test av faser och återstarter (8 nya tester: 3 godkända före, 7 efter; det åttonde förutsätter den gamla, en minut senare tidpunkten, se nedan). 1 000 slumpade fall med enfasladdning: 468 över gränsen på värsta fasen före, 0 efter.

- **Budgeten räknas per fas.** En bil som laddar på en fas kan ligga på den mest belastade fasen, och batteriet (tre faser, jämnt) får då bara det som ryms på just den fasen. Förut räknades bara total effekt, och värsta fasen kunde få 28 A mot gränsen 19 A.
- **Säkringsskyddet räknas först i varje styrrunda**, så att pausen, återstarten och batteriet alltid använder den senaste mätningen. Ökar lasten precis när bilen ska slås på igen blir det inget på- och avkommando.
- **Innan AXOS slår på laddboxen igen** (efter en paus eller en omstart) kontrolleras med den färskaste mätningen att minsta ström ryms, och minsta ström skrivs in först. Ryms den inte fortsätter pausen. Förut kunde en omstart under en säkringspaus ge ett kort påslag.
- **Minsta ström räknas som bekräftad bara när laddboxen visar den.** Saknas värdet släpps inte pausen.
- **Lyder inte laddboxen ett vanligt stopp** (planen vill inte ladda just nu) hålls strömmen nere tills stoppet gått fram, i stället för att sättas tillbaka till full ström.

## 3.6.2 (2026-12-26)

Rättningar efter ett fristående test över flera styrrundor (12 nya tester: 3 godkända före, 12 efter; testarens 24 funktionstester från förra gången går fortfarande igenom).

- **Säkringspausen går före planen.** Medan bilen är pausad för huvudsäkringen hålls laddboxen av och strömmen på minsta ström, även om planen blir gammal eller vill ladda. Förut kunde nästa styrrunda sätta tillbaka 16 A.
- **Stoppet upprepas** varje minut om laddboxen inte lydde, utan att vänta på de vanliga fem minuterna.
- **Säker ström innan laddboxen slås på igen.** Pausen släpps först när minsta ström har rymts med marginal i tre minuter och laddboxen redan står på minsta ström. Sedan slås den på.
- **En gemensam budget för batteriet och bilen.** Den ström bilen får reserveras innan batteriet får sitt tak för nätladdning, så att samma lediga marginal under huvudsäkringen (och effektgränsen) aldrig delas ut två gånger i samma minut. Bilen får välja först; batteriet får det som blir över.
- **En vald växelriktare som försvinner ersätts aldrig** av någon annan entitet, inte heller en från YAML. AXOS vägrar styra och ber dig välja igen.
- **Återställningen till full ström räknas som klar först när laddboxen visar den.** Syns inte laddboxens ström just då försöker AXOS igen.
- **Kontrollen efter installationen** räknar ett oändligt elpris som saknat.

## 3.6.1 (2026-12-26)

Rättningar efter ett fristående test av 3.6.0 (de 24 nya testerna: 11 godkända före, 24 efter).

- **Laddströmmen pausar i stället för att avrunda uppåt.** Ryms inte ens bilens minsta ström under huvudsäkringen eller effektgränsen pausas laddningen (direkt, utan väntetid), och den slås på igen först när minsta ström ryms med 0,5 kW marginal i tre minuter. Förut kunde AXOS be om 6 A fast bara 1 kW fanns kvar.
- **Utan mätvärden för säkringen** laddar bilen med minsta ström (eller det solen täcker), inte full ström.
- **Säkringsskyddet räknas varje minut även när batteristyrningen är av**, så att laddströmmen alltid har färska värden.
- **AXOS kontrollerar att laddboxen tog emot strömmen** och skriver igen om den visar något annat. Lyckas inte återställningen till full ström försöker AXOS igen tills den går fram.
- **Minsta ström över största** (felaktig inställning) ger aldrig mer än största.
- **Kontrollen efter installationen** får nu solprognosen (så att "ingen sol fast prognosen väntade sol" upptäcks) och räknar ett elpris som inte är en siffra som saknat.
- **AXOS gissar aldrig vilken växelriktare den ska styra.** Finns två kompletta växelriktare av samma märke (eller två sonnenBatterie) vägrar AXOS styra tills du valt en under den nya sidan Konfigurera → Växelriktaren. En entitet som en annan integration har registrerat används aldrig, även om namnet passar.
- **Victron:** din egen urladdningsgräns sparas en gång innan AXOS ändrar något, även när den är 0 W, och sätts tillbaka som den var.

## 3.6.0 (2026-12-26)

- **Engelska.** Guiden, Konfigurera, felmeddelandena och de viktigaste notiserna finns nu på engelska. Home Assistant visar AXOS på svenska om din profil är på svenska och annars på engelska (Home Assistant faller tillbaka på engelska för språk som AXOS inte har översatt). Notiser som AXOS skriver om din anläggning (till exempel varför AXOS gör något, nyheter och batteriets mätningar) är fortfarande på svenska.
- **Korten följer språket**, och en liten flagga (🇸🇪/🇬🇧) uppe till höger i AXOS-huvudet växlar språk i den webbläsaren. Texter som kommer från AXOS sensorer visas som de skrivits (på svenska).
- **AXOS i sidomenyn, utan att klistra in något.** AXOS lägger till "AXOS" i sidomenyn med de egna korten och dina sensorer för sol, huset, nätet och batterinivån ifyllda. Batteriets effekt fylls inte i, eftersom tecknet skiljer mellan märken. Dashboarden byggs om vid varje start och kan inte redigeras; vill du ändra i den skapar du en egen med `dashboard/axos-kort.yaml` som förut. Stängs av under Konfigurera → Notiser.
- **Kontroll efter installationen.** Efter ett dygn säger AXOS en gång vad som ser rätt ut och vad som bör kontrolleras: batterinivån som aldrig ändras eller ligger utanför 0–100 %, husets effekt som alltid är 0 eller ser ut att vara i W fast enheten säger kW, sol mitt i natten och elpris som saknas. Kontrollen körs även i skuggläge.
- **Laddström till laddboxen (valfritt, Konfigurera → Laddström till laddboxen).** AXOS sänker strömmen direkt när huvudsäkringen eller timmens effektgräns kräver det, höjer den högst en gång i minuten och följer solöverskottet när bilen ska ladda på sol. Aldrig under bilens minsta ström: räcker det inte pausas laddningen som förut. Easee styrs via laddboxens dynamiska gräns (släpper av sig själv efter 15 minuter om AXOS slutar svara); andra laddboxar via ett tal i ampere. Otestat mot riktig laddbox.

## 3.5.2 (2026-12-26)

- **Solpanelerna läses ur Forecast.Solar och frågas inte efter igen.** Sidan Solprognos visar vad AXOS hittat (effekt, lutning och riktning per panelyta). Lutning och riktning frågas bara efter om du anger panelernas effekt själv, och förlusterna bara när Open-Meteo används. Annars hoppas sidan över.

## 3.5.1 (2026-12-26)

- **Det syns alltid om ett fält får lämnas tomt.** Varje fält som får vara tomt heter "(valfritt: lämna tomt så väljer AXOS själv)" eller "(valfritt: lämna tomt om du inte har det)". Under varje fält står en förklaring som börjar med "Måste fyllas i.", "Välj på eller av." eller "Valfritt: lämna tomt …". Testerna kontrollerar att det stämmer för varje fält i guiden och i Konfigurera.
- **Sidan Batteriet i Konfigurera visar vad AXOS använder just nu** för varje valfri sensor (hittad av AXOS, vald av dig eller ingen hittad).
- **AI-hjälp för fakturan på fler ställen:** avgifter, såld el och effektavgift länkar till en färdig fråga att klistra in tillsammans med fakturan. Den nya del 2 räknar ut effektavgiftens regler ur elnätsfakturan och nätbolagets prislista.
- **Räkneexempel för slitaget:** batteriets pris delat med kapacitet × cykler × 2, och vad det betyder för när AXOS laddar.

## 3.5.0 (2026-12-26)

- **Lugnare installationsguide:** högst fem frågor per sida, och "Steg 4 av 9" högst upp så att man ser hur långt det är kvar. Batteriet, effektavgiften och avgifterna är uppdelade på korta sidor. Har du ingen effektavgift hoppar guiden över de sidorna. Effektavgiftens regler kontrolleras tillsammans på sista sidan.
- **Konfigurera är en meny** med korta avdelningar (avgifter, såld el, batteri, huvudsäkring, effektavgift, sol, bil och laddbox, laddregler, tider, sol och billig el, fler bilar, jämförelse, notiser) i stället för en sida med ett sjuttiotal fält. Ändringarna samlas och sparas med "Spara och stäng". Menyn visar hur många värden som är ändrade men inte sparade.
- Innehåller också rättningarna i 3.4.1.

## 3.4.1 (2026-12-26)

Rättningar efter ett fristående test av de nya märkena (38 av 40 godkända nu mot 23; de två som återstår är kända begränsningar) och av kontrollen av kommandon.

- **Rätt enhet:** AXOS tar bara entiteter från den valda integrationen och alla från samma enhet. Tidigare kunde en annan växelriktare eller integration med liknande namn väljas.
- **Kontroll innan styrningen slås på:** att alla lägen finns, att Deyes alla program är kompletta och att Huawei-batteriets enhet hittas.
- **Brukarens inställningar ställs tillbaka,** sparade över omstarter: Victrons urladdningseffekt (även obegränsat, −1), Enphase och Teslas reservnivå och nätladdning. Deye: alla program AXOS ändrat ställs tillbaka, så att ingen nätladdning till 100 % ligger kvar i ett program som upprepas varje dag.
- **Lägsta tillåtna laddeffekt:** begär säkringsskyddet mindre än växelriktaren tar emot laddar AXOS inte alls, i stället för att skriva växelriktarens lägsta värde.
- **Huawei:** varje sänkning av effekten skickas (tidigare inte sänkningar under 100 W), och en laddning som pågick före en omstart stoppas.
- **GoodWe och andra utan effektstyrning:** när säkringen stoppar laddningen medan bilen laddar hålls batteriet för bilen.
- **Ett släpp kontrolleras:** ignorerar växelriktaren avstängningen görs den om tills den fastnar.
- **Kontrollen av kommandon** har en relativ tolerans: en ignorerad sänkning på 0,4 kW räknas inte längre som genomförd.
- **Nekad påslagning** glömmer inte ett tidigare väntande släpp (batteri och laddbox).
- **Uppstart utan mätvärden:** ingen nätladdning förrän säkringsskyddet ser husets last.
- **Feed-in First** slås på först när växelriktaren bekräftat golvet.
- Sungrow-drivrutinen fungerar med både mkaiser- och MHultman-integrationen.

## 3.4.0 (2026-12-26)

- **Elva märken till:** Huawei (huawei_solar), Sungrow (sungrow_modbus), SolarEdge (solaredge_modbus_multi), GoodWe (inbyggd), SolaX Gen4–Gen6 (solax_modbus, fjärrstyrning), Deye/Sunsynk (solarman, Time of Use), Victron ESS, Enphase (inbyggd), Tesla Powerwall (teslemetry), sonnenBatterie och GivEnergy (GivTCP). Drivrutinerna är skrivna efter källkoden till respektive integration och testade mot låtsasenheter, men **ingen är provad på en riktig anläggning än**. Se docs/MARKEN.md för hur varje märke styrs och vad som är osäkert.
- **Märken som inte kan styra laddeffekten** (FoxESS Cloud, GoodWe, Victron, Enphase, Tesla) laddar bara när hela batteriets effekt ryms under huvudsäkringen och effektavgiften, annars inte alls. Tidigare kunde FoxESS Cloud ladda med full effekt trots en lägre gräns.
- **Laddeffekten avrundas alltid nedåt och en sänkning skrivs alltid**, så att den aldrig ligger över säkringsgränsen (stresstestet hittade 100–150 W för mycket hos Sungrow innan rättningen).
- Felet syns i loggen när ett släpp inte går fram.
- **Tester:** varje märke körs genom laddning, håll, normalläge, försäljning, släpp, säkringsgräns, sänkt effekt, kommandon som inte genomförs, avbrott, hela installationsguiden och 30 slumpade dygn med avbrott och tysta fel. Ett vanligt dygn kostar 4–28 skrivningar beroende på märke.

## 3.3.0 (2026-12-26)

- **AXOS kontrollerar att växelriktaren gjorde som den blev tillsagd.** foxess_modbus visar det skrivna värdet i 5 sekunder och läser sedan det verkliga. 45 sekunder efter en skrivning jämför AXOS därför vad växelriktaren faktiskt står på med vad AXOS skrev. Har kommandot inte fastnat visar Styr batteriet "fel" med vad som inte genomfördes. Händer det tre rundor i rad släpper AXOS växelriktaren och försöker igen senare, som vid ett avbrott. Kontrollen läser bara, den skriver ingenting extra.
- **FoxESS Cloud läses tillbaka efter varje ändrat laddfönster.** Svarar molnet ok utan att ändra något räknas det som ett fel, och ett stopp försöks igen tills det går fram.
- **Två tryck på AV under ett avbrott** gör inte längre att AXOS glömmer det väntande släppet.
- **Laddboxen:** kastar laddboxens integration ett fel när styrningen stängs av, försöker AXOS ändå igen tills laddboxen är på.
- **Säkringsskyddet:** syns bara en del av faserna och totalen saknas, laddar AXOS inte från nätet alls (även direkt vid uppstart) och säger till.
- **Effektavgiften vid sommar- och vintertid:** natten då klockan ställs om räknas rätt. Tidsräkningen sker nu i UTC.
- **Skrivningarna till växelriktaren är oförändrade,** cirka 18 per dygn i simuleringen.

## 3.2.3 (2026-12-26)

Rättningar efter ett andra fristående stresstest (27 nya fall, 22 godkända nu mot 13 förut; resten är medvetna val).

- **Avstängning under ett avbrott glöms inte bort.** Stänger du av Styr batteriet eller laddboxstyrningen medan växelriktaren eller laddboxen inte svarar, försöker AXOS släppa igen tills det går fram. Tidigare kunde växelriktaren bli stående i laddning.
- **Laddningen stoppas även när läget är okänt.** Efter en omstart, eller efter en skrivning som misslyckades, räknar AXOS med att växelriktaren kan stå i laddning. Saknas batterinivån stoppas laddningen då ändå.
- **Golvet följer batterinivån även över maxnivån.** Vid till exempel 95 % och maxnivå 90 % sattes golvet till 90 %, så batteriet kunde släppa ner till 90 % (i Feed-in First ut på nätet). Nu blir golvet 95 %.
- **Säkringsskyddet behåller gränsen när givarna försvinner,** och säger till efter en timme. Syns bara en del av faserna och ingen total räknas det som saknad mätning, inte som att de andra faserna är lediga.
- **Effektavgiften räknar i Home Assistants tidszon,** även när datorn själv går i UTC. Tidigare kunde mätningen och planen hamna en timme isär och fönstret (t.ex. 07–19) bli förskjutet.
- **Effektavgiften:** sista minuten i en månad räknas inte längre in i nästa månad, den pågående kvarten räknas inte två gånger i planen, och gränsen ligger kvar i upp till 10 minuter om nätmätningen tappas.
- **Skrivningarna till växelriktaren är oförändrade,** cirka 18 per dygn i simuleringen, även när Modbus hackar. Golvet skrivs inte om för ändringar under en procentenhet och laddeffekten inte för ändringar under 0,1 kW, för att spara växelriktarens minne.

## 3.2.2 (2026-12-26)

- **Styrningen kommer tillbaka efter en omstart.** Efter en uppdatering eller omstart av Home Assistant är växelriktaren och planen ofta inte klara när AXOS startar. Tidigare gav AXOS då upp direkt och blev stående i skuggläge. Nu försöker AXOS igen varje minut i upp till 15 minuter, med samma säkerhetskrav som förut. Medan AXOS väntar visar Styr batteriet `återupptar` och vad den väntar på. Notisen "AXOS styr inte" kommer bara om det fortfarande inte går efter 15 minuter. Stänger du av Styr batteriet under tiden slutar AXOS försöka.

## 3.2.1 – 2026-12-26

Stabilitetsuppdatering efter ett fristående stresstest (70 riktade fall, 25 000 slumpade beslut och ett simulerat driftår). Före: 39 av 70 godkända. Efter: 63 av 70, och de 7 som återstår är kända begränsningar (se nedan). Stresstestet ingår nu i AXOS egna tester.

- **Belastningsskyddet når alltid växelriktaren.** Skrivskyddet (högst en skrivning per minut) kunde hålla kvar en hög laddeffekt i upp till 60 sekunder efter att skyddet sänkt den. Nu går en sänkning av laddeffekten, att lämna Force Charge och att höja lägsta nivån alltid igenom direkt.
- **Laddning från nätet stoppas om batterinivån försvinner** (efter två minuter, eller direkt om planen också är gammal).
- **Rätt kvart utförs.** AXOS utför bara beslutet för kvarten som pågår, aldrig en kvart som inte börjat eller redan passerat, och litar inte på en plan som säger sig vara gjord i framtiden.
- **Avstängning vinner alltid.** Stängs styrningen av medan en styrrunda pågår släpps växelriktaren igen när rundan är klar. Ett misslyckat släpp sägs och försöks igen, i stället för att rapporteras som klart.
- **Laddboxen:** AXOS släpper inte ägarskapet för en paus förrän laddboxen faktiskt syns vara på igen, även om brytaren var borta en stund eller tyst ignorerade kommandot. Bilen blir inte stående oladdad.
- **Elbilsskyddet** släpper inte när laddboxens effektsensor försvinner (högst en timme), när planen blir gammal eller när belastningsskyddet pausar laddningen. Batteriet laddas inte ur i bilen.
- **Belastningsskyddet:** höjer taket högst en gång per minut hur ofta det än anropas, behåller taket i upp till en timme om mätvärdena försvinner, och använder husets totala effekt när bara en del av faserna syns.
- **Klar-tid för bilen räknas i verklig tid**, så natten då sommartid börjar inte ger en timme för mycket.
- **Laddvakten** larmar när batteriets nivå sjunker trots att AXOS laddar.
- Orimliga värden (oändliga eller ogiltiga effekter) skickas aldrig till växelriktaren eller laddboxen.
- En växelriktare utan håll-läge och lägsta nivå (Annan växelriktare) rapporteras ärligt som egen automatik i stället för "håller".
- **Nytt i AXOS:** efter en uppdatering med nya inställningar visar AXOS en notis en gång, med var de ställs in. Först ut: effektavgiften, för den som uppdaterat från en äldre version.
- Dashboarden har ett kort för effektavgiften: topparna när den är på, annars var man slår på den.

Kända begränsningar som stresstestet fortfarande underkänner: en skrivning som växelriktaren tyst ignorerar upptäcks av laddvakten och konfliktvakten efter en stund, inte direkt (att läsa tillbaka direkt ger falsklarm med riktiga integrationer). FoxESS Cloud kan inte styra exakt effekt och har ingen tidsgräns för laddfönster. En trasig plan ger normalläge i stället för ett felmeddelande.

## 3.2.0 – 2026-12-26

- **Effektavgift: AXOS kapar effekttoppar.** Nytt kapitel i installationsguiden (och under Konfigurera) med nätbolagets regler: pris per kW och månad, högsäsongsmånader och pris övriga månader, antal toppar i snittet, en topp per dygn, bara vardagar, vilka timmar som räknas, andel som räknas kl 22–06, mätperiod (timme eller kvart), egen maxnivå och sensor för nätets effekt.
- AXOS mäter nätets medeleffekt per timme och sparar månadens toppar (även över omstarter). Bara toppar som hamnar bland månadens högsta kostar något, och planen räknar varje kW över dygnets gräns till priset delat med antalet toppar. Batteriet sparas till dyra toppar, och nätladdning och billaddning läggs så att de inte skapar nya.
- Realtidsvakt: sänker laddningen från nätet och låter batteriet hjälpa huset när timmen annars blir en ny dyr topp. Huvudsäkringen går före.
- Ny sensor **AXOS Effekttoppar**: snittet, topparna, tröskeln, avgiften hittills och gränsen just nu.
- 27 nya tester, bland annat sensorer som försvinner, omstarter mitt i timmen, trasig sparfil, klockan som hoppar, sommartid och en växelriktare som slutar svara.

## 3.1.6 – 2026-12-25

- Loggorna har rätt storlek enligt Home Assistants krav (kortaste sidan minst 128 px), och den mörka ikonen som var identisk med den vanliga är borttagen. Krävs för Marketplace-katalogen.

## 3.1.5 – 2026-12-25

- README: installationen beskriver nu Home Assistants inbyggda Marketplace (Home Assistant 2026.11 och senare). HACS gäller bara äldre versioner.
- Automatiska kontroller på GitHub (HACS/Marketplace och Hassfest) inför ansökan till Marketplace-katalogen. `hacs.json` anger att AXOS är byggt för Sverige.

## 3.1.4 – 2026-12-25

- Länken "Stötta AXOS" längst ner i vyn Mer leder till AXOS sida på Ko-fi (ko-fi.com/axosenergy). Samma länk finns i README, och GitHub visar en Sponsor-knapp på repot.
- README: namnet på upphovspersonen och en uppdaterad lista över provad hårdvara.

## 3.1.3 – 2026-12-23

- Installationsguiden frågar nu efter sensorerna per fas på elnätssidan, och fyller i FoxESS Grid Consumption R, S och T av sig själv när de finns. Tidigare fanns de bara under Konfigurera, så den som bara gick igenom guiden fick ett belastningsskydd som räknade på husets totala effekt och inte såg en enskild hårt belastad fas (till exempel bastun).

## 3.1.2 – 2026-12-23

- **Rättat:** AXOS vägrade slå på styrningen för att HEOS knapp för billaddning (visa bilknapp / styr billaddning) var på. Nu hindrar bara HEOS brytare *Styr batteriet* AXOS från att styra.
- **Belastningsskyddet kan använda effekt per fas** när strömmen per fas saknas, till exempel FoxESS Grid Consumption R, S och T. AXOS föreslår dem själv under Konfigurera om de finns, och räknar om effekten till ström.
- Kapacitetsmätningen väntar sex minuter (förut tre) efter en snabb laddning innan ett mätfönster avslutas, så att även en batterinivå som uppdateras med flera minuters fördröjning hinner ikapp.

## 3.1.1 – 2026-12-23

- **Batteriet glider aldrig under lägsta nivån.** Natten 22–23 december lönade det sig inte att ladda, och batteriet blev stående vid lägsta nivån (10 %) i timmar för första gången. Batteriets egen förbrukning (styrning och värme, ungefär 0,1 kW, förbi växelriktaren) drog sedan ner det till 5 %, och där tar batteriet bara emot 0,4 kW. Tre fel i planen rättas:
  - Planen räknade som om batteriet låg på minst lägsta nivån, även när det låg under. Den trodde allt var i ordning och laddade aldrig upp. Nu räknar planen med den verkliga nivån och laddar upp ett batteri som ligger under lägsta nivån.
  - Planen räknar med batteriets egen förbrukning och lägger in en påfyllning på en billig kvart innan nivån glider under lägsta nivån. Förbrukningen mäts när batteriet står still (syns under `egenforbrukning` i Inlärda värden). Innan den är uppmätt räknas med 0,1 kW.
  - Via FoxESS-molnet, där kommandon kan komma fram sent, håller planen sig 2 procentenheter över lägsta nivån. Lokalt (Modbus) siktar den på lägsta nivån.
- **Skyddsnät:** hamnar batteriet ändå 1 procentenhet under lägsta nivån (t.ex. för att batteriet rättar sin nivå nedåt) laddar AXOS direkt upp till 2 över den, oavsett pris och även utan plan. Belastningsskyddet gäller som vanligt, och laddningen lärs inte in som batteriets maxeffekt.
- I simuleringen av sådana nätter gick 3.1.0 ner till 0 %, och 3.1.1 höll sig vid lägsta nivån.

## 3.1.0 – 2026-12-23

- **Belastningsskydd för huvudsäkringen.** AXOS följer husets verkliga last och sänker batteriets nätladdning innan säkringen blir överbelastad, till exempel när bastu, ugn och vattenkokare går samtidigt mitt i natten. Med elmätarens strömsensorer per fas (välj dem under Konfigurera) ser skyddet varje fas, annars husets totala effekt. Ryms ingen laddning alls pausas den och batteriet hjälper huset, och tar huset ensamt mer än säkringen klarar hjälper batteriet till oavsett plan (så länge det inte är på sin lägsta nivå). Skyddet reagerar direkt när lasten ändras, inte bara en gång i minuten, och höjer laddningen försiktigt igen efteråt. En sänkning lärs aldrig in som batteriets tak. I simuleringen gick den mest belastade fasen från 35 A till under 23 A, och den enda överlast som återstår är när huset ensamt tar mer än säkringen och batteriet redan är tomt.
- **Rättat (allvarligt):** stängde man av styrningen inom en minut efter att AXOS skrivit Force Charge, stoppade skrivskyddet återgången till Self Use, och växelriktaren blev stående i Force Charge. Ett släpp (styrningen av, Home Assistant stängs, AXOS ger upp) går nu alltid igenom. Hittat av ett test som bara slog larm mitt i natten, när planen laddar.
- **Kapacitet, huvudsäkring och faser kan ändras under Konfigurera.**
- **Fart-zoner.** AXOS mäter hur mycket effekt batteriet tar när det börjar bli fullt (78–90 % och 90–100 %), och planen räknar med att laddningen går långsammare dit upp. Då stämmer planens förväntade batterinivå på morgonen bättre med verkligheten, och billiga kvartar används där de faktiskt gör nytta. Värdena syns under `laddfart` i Inlärda värden och följer årstiden (de senaste 14 dygnen).
- **Kapaciteten mäts nu nästan exakt.** Antagandet om förluster gjorde att mätningar under laddning visade lite för lite och mätningar under urladdning lite för mycket, så att ett 15,6 kWh-batteri mättes till ungefär 16,3 kWh. Nu vägs de två riktningarna ihop så att felen tar ut varandra: Har batteriet bevisligen ändrats (tre överens i rad) ersätter de nya mätningarna de gamla. Ett mätfönster avslutas dessutom bara när batteriet har vilat några minuter, så att en batterinivå som uppdateras med fördröjning hinner ikapp: i simuleringen mäts elva av tolv batterier inom 3 % (de flesta runt 1 %), och det med fem minuters fördröjning inom 5 % (förut 6–11 %).
- **Frågor och idéer direkt i appen.** Kortet `axos-feedback-card` (på fliken MER) har tre knappar: ställ en fråga, föreslå en idé och rapportera ett fel. De öppnar ett färdigt ärende på GitHub med AXOS- och Home Assistant-versionen ifyllda, inget annat, och inget skickas förrän du själv trycker på knappen där.
- Fler tester som bara fungerade vid vissa klockslag (runt klar-tiden för bilen och mitt i natten) körs nu med fast tid. Hela snabbsviten körs dessutom vid flera låtsade klockslag, nyårsafton och nätterna när klockan ställs om (`AXOS_FAKE_NOW`).
- Korten visar nu alltid rätt version (den hämtas från integrationen i stället för att stå i koden).

## 3.0.3 – 2026-12-23

- **AXOS säger till när batteriet inte laddar.** Om AXOS har beordrat nätladdning i sammanlagt en halvtimme under natten men batterinivån står still, kommer en avisering (en gång, och igen först om det har fungerat emellan). Vanliga orsaker är att växelriktarens fjärrstyrning eller arbetsläge inte är aktiverat, ett larm i växelriktaren, eller ett batteri som är för kallt för att ta emot laddning. Brytaren Styr batteriet visar `laddar_inte`.
- **AXOS märker när något annat styr växelriktaren** (FoxESS-appen, molnet, en automation eller ett annat styrsystem). Ändras AXOS värden utifrån tre gånger inom en timme skriver AXOS högst var femtonde minut i stället för att slåss om växelriktaren varje minut, och säger till en gång.
- **Rättat:** en effektsensor utan enhet lästes alltid som kW, så 7 500 W blev 7 500 kW. Nu räknas ett tal över 100 utan enhet som watt. Gäller batteriets, husets, solens och bilens effekt.
- Nya tester med konstiga växelriktare och tröga batterier: kommandon som når fram flera minuter sent via moln, skrivningar som nekas, batterier som vaknar långsamt, BMS som vägrar ladda i kyla, sensorer som fastnar, en effektsensor med omvänt tecken (fungerar, eftersom AXOS läser beloppet), en växelriktare som aldrig laddar, natten när klockan ställs om (23- och 25-timmarsdygn), och allt på en gång. Laddvakten larmar aldrig i onödan för något av de vanliga fallen eller de tolv påhittade batterierna.

## 3.0.2 – 2026-12-23

- Samma rättning som HEOS 2.3.11: avvikande kapacitetsmätningar kastas (mer än 25 % från medianen, tre överens i rad följs), mätfönstret börjar om efter en omstart, och gamla avvikande mätningar städas en gång. Mätningar som flyttas från HEOS städas på samma sätt.
- Snabbtest: `python -m pytest -m "not slow"` tar under en minut. Fullt facit kör allt.

## 3.0.1 – 2026-12-22

- Samma rättningar som HEOS 2.3.10: batteriets inbromsning mot fullt tas inte för ett tak (inlärning bara under 78 %, sänkning först efter två fönster i rad, inbromsning känns igen), omprov direkt till värdet före en sänkning, och växelriktaren får nu veta när ett omprov höjer gränsen.
- En gräns sparad av HEOS 2.3.9 eller äldre (eller AXOS 3.0.0) används inte: AXOS börjar om från startvärdet.
- Tolv påhittade batterier i testerna.

## 3.0.0 – 2026-12-22

- **HEOS heter nu AXOS (Adaptive eXtended Operating System).** Domänen är `axos_energy`, och entiteterna heter `sensor.axos_...`, `switch.axos_...` och så vidare. Första siffran ökar eftersom man behöver lägga till integrationen på nytt och byta entitetsnamn i sin dashboard.
- **Flytt från HEOS:** installationsguiden hittar en befintlig HEOS och erbjuder att flytta inställningarna och allt HEOS har lärt sig (kapacitet, verkningsgrad, maxeffekt, bilens laddningar, solhistorik och jämförelsens räknare). HEOS egna filer lämnas orörda, så det går att gå tillbaka. AXOS startar i skuggläge och vägrar slå på styrningen så länge HEOS styr.
- **Robustare start:** en trasig solhistorik eller sparfil får inte längre hela integrationen att vägra starta. Filen sparas som `*.trasig` och inlärningen börjar om på den delen. (Hittat när flytten testades.)
- **AXOS egna dashboard-kort** följer med integrationen (`custom:axos-header-card`, `axos-flow-card`, `axos-now-card`, `axos-plan-card`, `axos-chart-card`, `axos-comparison-card`, `axos-learned-card`, `axos-nav-card`), med en färdig dashboard i `dashboard/axos-kort.yaml`. Inget behöver installeras från HACS. Dashboarden med Home Assistants egna kort finns kvar.
- Planens kvartar (`slots` på `sensor.axos_batteriplan`) har fått köppriset som sjunde fält, för diagrammet.
- Historikkort som läser Home Assistants egen statistik: dagens nyckeltal (`axos-kpi-card`), produktion och förbrukning Dag/Vecka/Månad (`axos-energy-card`), batterinivån bakåt i tiden (`axos-soc-card`) och effekten de senaste timmarna (`axos-power-card`). Prisdiagrammet visar också nätflödet i planen.
- Ny ikon och logga för AXOS.
- Planering och styrning är oförändrade: alla tester från 2.3.9 går igenom och alla 109 simulerade dygn ger exakt samma siffror som facit för 2.3.9.

## 2.3.9 – 2026-12-22

- **Felrättning:** efter tre fel i rad (till exempel ett kort Modbus-avbrott) gav HEOS upp för gott och tog aldrig tillbaka styrningen av sig själv. Ett avbrott på några minuter kunde kosta en hel natts laddning. Nu försöker HEOS ta tillbaka styrningen efter 10 minuter, sedan 20, 40 och högst 60 minuter mellan försöken, och väntetiden går tillbaka till 10 minuter efter en timme utan fel. Så länge växelriktaren inte ens kan släppas tar HEOS inte tillbaka den. Du får en notis när HEOS släpper styrningen, och `switch.heos_styr_batteriet` visar `gav_upp` och `forsoker_igen`.
- **Ny realistisk simulering (`tests/sim_real.py`, `tests/test_real_nights.py`):** hela nätter och dygn minut för minut mot en anläggning med omvandlingsförlust, uppstart, eget batteritak, kyla, Modbus-avbrott, en växelriktare som själv hoppar till Self Use och lastströmmar per fas. Hittade felet ovan, och visar att huvudsäkringen kan överskridas på en fas när huset drar mycket under en nätladdning (säkringsskydd i realtid byggs härnäst; testet är markerat som känt fel tills dess).

## 2.3.8 – 2026-12-21

- **Felrättningar (maxeffekt), hittade med 30 nya tester för verklig hårdvara (`tests/test_real_world_battery.py`):**
  - Växelriktaren behöver en till två minuter att gå upp i effekt efter Force Charge. De första två minuterna av varje laddblock, och efter varje ny effekt, räknas nu inte.
  - Visar batterisensorn 0 eller nästan 0 (Modbus hackar, växelriktaren lyder inte) lärs ingenting. Mätningen börjar om när värdena är tillbaka. Antalet kastade mätningar syns på `sensor.heos_inlarda_varden`.
  - Två laddblock blandas aldrig i samma mätning.
  - Ett lägre tak hittas fortfarande, men gränsen sänks högst till hälften per mätning.
  - Brus i sensorn får inte längre gränsen att vandra nedåt.
- Testerna täcker även enheter (W, kWh, Wh, °F), räknare som nollställs eller hoppar, BMS-omkalibrering, frusen batterinivå, växelriktarens egna gränser, avbrott, och FoxESS Cloud med förlorade svar, avbrott, anropstak och midnatt.

## 2.3.7 – 2026-12-21

- README omskriven: beskriver vad HEOS gör, med en kort förklaring där det behövs. Begränsningar står kvar som "Det här stöds i dag" och "Provas härnäst". Jämförelsen med andra system, till exempel EMHASS, beskrivs utifrån vad den gör. Bara text.

## 2.3.6 – 2026-12-21

- README: vad som är bekräftat på riktig hårdvara efter första kvällen med styrning (nätladdning, spara batteriet), och lärdomen om omvandlingsförlusten. Bara text.

## 2.3.5 – 2026-12-21

- **Felrättning (maxeffekt).** Inlärningen jämförde begärd effekt (det växelriktaren tar från nätet) rakt av med batteriets uppmätta effekt. Växelriktarens omvandlingsförlust (cirka 5 %) tolkades då som att batteriet inte klarade mer, och gränsen sänktes steg för steg under en nätladdning. Hittades första kvällen med riktig styrning: 7,5 kW begärt, 7,14 kW i batteriet.
- Nu jämförs uppmätt effekt med begärd effekt gånger laddverkningsgraden. Är förlusten större än antaget känner HEOS igen det (uppmätt effekt sjunker i samma takt som den begärda) och lär sig förlusten i stället för att sänka gränsen. Förlusten syns som `omvandling_pct` på `sensor.heos_inlarda_varden`.
- En maxeffekt som sparats av den gamla inlärningen används inte. HEOS börjar om från startvärdet.
- Nya tester med riktiga förluster, bland annat exakt det fall som hände.

## 2.3.4 – 2026-12-21

- Installationsguiden och README förklarar kapaciteten: skriv den användbara kapaciteten från databladet. Den är måttstocken för batteriets hälsa, medan planen räknar med HEOS egen mätning så snart den finns. Bara text, ingen ändring av beteendet.

## 2.3.3 – 2026-12-21

- Planen räknar bara med maxeffekt som batteriet bevisligen har levererat. När HEOS provar uppåt ber den växelriktaren om lite mer, men planen räknar inte med att det lyckas. Tidigare kunde planen under ett försök räkna med provvärdet.
- "Klarade" betyder nu det batteriet faktiskt levererade, inte det HEOS bad om.
- `sensor.heos_inlarda_varden` och planen visar vilken effekt planen räknar med (`planen_raknar_med_kw`, `max_power_kw_planning`).
- Efter en omstart börjar HEOS från det bevisade värdet, inte från ett pågående försök.

## 2.3.2 – 2026-12-21

- Maxeffekten provas uppåt igen efter en vecka i stället för 30 dagar.
- Sänks maxeffekten tydligt (mer än 3 % under det batteriet senast klarade, till exempel en kall natt med batteriet i ett kallförråd) provar HEOS igen redan nästa dygn. Är batteriet fortfarande trögt då väntar HEOS en vecka igen.
- `sensor.heos_inlarda_varden` visar nu även senast klarade effekt, när taket hittades och om hur många dygn nästa försök uppåt sker.
- Gäller bara när HEOS styr. I skuggläge lärs maxeffekten fortfarande inte.

## 2.3.1 – 2026-12-20

- README faktagranskad rad för rad mot koden och testerna. Rättat: antal tester, siffrorna för vad simuleringen visar (nu bara sådant testerna faktiskt kräver), beskrivningen av vad en drivrutin måste ha, lista över sensorer.
- `hacs.json` tillagd så att HACS kan läsa arkivet som anpassat arkiv.
- Ingen ändring av beteendet.

## 2.3.0 – 2026-12-20

Allt HEOS lär sig är synligt.

- Ny sensor `sensor.heos_inlarda_varden` med alla inlärda värden och varje enskild mätning (batteri, verkningsgrad, effekt, bil, sol, förbrukning, aviseringar).
- Dashboard-kortet "Vad HEOS har lärt sig" visar allt det, med de senaste mätningarna.
- Solinlärningen visar nu hur mycket prognosen rättas (medel, lägst, högst) och hur säker HEOS är.
- Test som misslyckas om HEOS sparar något nytt som inte syns.

## 2.2.0 – 2026-12-20

HEOS lär sig batteriets verkningsgrad.

- Ny inlärning: verkningsgraden (tur och retur) mäts ur batteriets energiräknare över hela varv, med korrigering om batterinivån slutar något högre eller lägre. Fem godkända mätningar krävs. Tills dess gäller 95 % in och 95 % ut. Det uppmätta värdet hålls inom tio procentenheter från det förvalda, och omöjliga mätningar kastas.
- Planen, kapacitetsmätningen och jämförelsen använder samma verkningsgrad.
- Nya attribut på `sensor.heos_batteriplan`: `efficiency_status`, `efficiency_measurements`, `efficiency_round_trip_pct`.
- Dashboarden visar verkningsgraden och säger tydligt när "högsta effekt" bara är ett startvärde.
- Rättning av texten i 2.1.1: README sa att verkningsgraden går att ändra under Konfigurera, men det fältet finns inte. Borttaget.

## 2.1.1 – 2026-12-19

Rättningar i texten och en död inställning borttagen. Ingen ny funktion.

- README sa att HEOS lär sig batteriets verkningsgrad. Det stämde inte: verkningsgraden är ett fast värde. Rättat.
- Ny tabell i README över vad HEOS lär sig i skuggläge och vad som kräver att HEOS styr. Viktigast: batteriets maxeffekt lärs bara under en nätladdning som HEOS själv begär, aldrig i skuggläge. Låst med tester (`tests/test_shadow_learning.py`).
- Borttagna inställningarna `use_learned_efficiency` och `learned_efficiency_max_dev`: de gjorde ingenting.

## 2.1.0 – 2026-12-17

Första numrerade utgåvan av andra generationen.

- Sol, batteri och billaddning enligt README (skuggläge först, styr först när du slår på det).
- Färdig dashboard (`dashboard/heos-dashboard.yaml`) med bara Home Assistants egna kort. Du väljer själv vilka kort och bilknappar som syns. Stöd för flera bilar.
- Jämförelse mellan Utan batteri, Self Use, HEOS och ett valfritt annat system. EMHASS hittas automatiskt om det finns. Öppet och rättvist: bara minuter med färska data, alla system över samma minuter.
- Avgifter och batteriets slitagekostnad kan ändras under Konfigurera.
- Felrapporten läser versionen från `manifest.json`.
