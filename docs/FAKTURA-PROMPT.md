# Fyll i avgifterna med hjälp av en AI

Del 1 gäller avgifterna per kWh, del 2 (längst ner) effektavgiften per kW.

Avgifterna avgör vad AXOS tror att varje kWh kostar, och därmed när batteriet laddas och urladdas.
Fel värden ger en dålig plan som ser sämre ut än den är. Så här får du rätt värden utan att räkna själv.

1. Ta fram din **senaste hela elhandelsfaktura** och din **senaste hela elnätsfaktura** (samma månad, som PDF eller bilder).
2. Öppna en AI-assistent som kan läsa bilagor, till exempel Claude.
3. Ladda upp båda fakturorna och klistra in texten nedan.
4. Läs svaret. Allt som AI:n markerar som osäkert ska du kontrollera mot fakturan innan du skriver in det.

> Det du laddar upp går till den AI-tjänst du själv väljer. AXOS skickar ingenting.

## Prompten (kopiera allt)

```
Du hjälper mig fylla i sex avgifter i AXOS Energy, ett Home Assistant-tillägg för batteristyrning.
Jag bifogar min senaste elhandelsfaktura och min senaste elnätsfaktura (båda för samma hela månad).
Läs dem noggrant och ta fram värdena nedan. Gissa ALDRIG: är du osäker på ett värde, skriv "OSÄKER"
och fråga mig vad du behöver veta.

REGLER
- Alla belopp ska vara i kronor per kWh (kr/kWh), inte öre. Öre delas med 100.
- Räkna bara RÖRLIGA avgifter som gäller per förbrukad eller såld kWh.
  Ta ALDRIG med fasta avgifter: månadsavgift, abonnemang, fast avgift, effektavgift (kr per kW) eller
  elcertifikat som är en fast summa per månad.
- Spotpriset (börspriset) själv ska INTE med. AXOS hämtar det från Nord Pool.
- Om fakturan visar olika priser för dag/natt, vinter/sommar eller olika nivåer: skriv upp alla
  och fråga mig vilket som gäller.
- Visa för varje värde var på fakturan du hittade det och hur du räknade.

DE SEX VÄRDENA
1. Momsfaktor: 1,25 (25 % moms).
2. Elhandelsavgift (exkl. moms), kr/kWh: allt per kWh som elhandlaren lägger PÅ spotpriset, utan moms.
   Till exempel påslag, elcertifikat per kWh, ursprungsgarantier per kWh. Inte spotpriset, inte månadsavgiften.
3. Elnätets överföringsavgift (exkl. moms), kr/kWh: nätbolagets rörliga elöverföring per kWh, utan moms.
   Inte fast avgift och inte effektavgift.
4. Energiskatt (inkl. moms), kr/kWh: skatten per kWh MED moms. Visar fakturan den utan moms, multiplicera med 1,25.
5. Avdrag på såld el, kr/kWh: hur mycket elhandlaren drar av från spotpriset när jag säljer el (ersättning = spotpris minus detta).
   Finns ingen såld el på fakturan eller står det inte där: skriv OSÄKER och fråga mig.
6. Nätnytta för såld el, kr/kWh: ersättning från nätbolaget per såld kWh. Står ofta på nätfakturan som "nätnytta"
   eller "ersättning för inmatning". Räkna inte med skattereduktionen (den ingår inte).

SVARA SÅ HÄR
A. En tabell: nummer, värde (kr/kWh med fyra decimaler), var på fakturan, uträkning.
B. En lista "OSÄKERT" med allt du inte är säker på och vad jag ska kontrollera.
C. Ett block "SKRIV IN SÅ HÄR" med exakt dessa sex rader i den här ordningen, med decimalkomma:
   Momsfaktor: ...
   Elhandelsavgift (exkl. moms): ...
   Elnätets överföringsavgift (exkl. moms): ...
   Energiskatt (inkl. moms): ...
   Avdrag på såld el: ...
   Nätnytta för såld el: ...
D. En kontrollräkning: vad en kWh kostar mig i rörliga avgifter vid ett spotpris på exakt 1,00 kr/kWh inklusive moms:
   (1,00 / 1,25 + värde 2) * 1,25 + värde 3 * 1,25 + värde 4.
   Visa uträkningen, så att jag kan jämföra med fakturan.
```

## Kontrollera själv
Kontrollräkningen i svaret ska hamna nära det du själv ser på fakturorna. Skiljer det mer än några öre, fråga AI:n varför.

---

# Del 2: Effektavgift (bara om din elnätsfaktura har en avgift per kW)

Har ditt nätbolag en **effektavgift** (kr per kW för månadens högsta timmar) kan AXOS hålla nere topparna. Reglerna skiljer sig mellan nätbolagen. Låt en AI läsa elnätsfakturan, och gärna nätbolagets prislista eller webbsida om effektavgiften, och räkna ut vad du ska skriva under **AXOS → Konfigurera → Effektavgift**.

## Prompten för effektavgiften (kopiera allt)

```
Du hjälper mig fylla i effektavgiften i AXOS Energy, ett Home Assistant-tillägg för batteristyrning.
Jag bifogar min elnätsfaktura och, om jag har den, nätbolagets prislista eller text om effektavgiften.
Gissa ALDRIG: är du osäker på ett värde, skriv "OSÄKER" och fråga mig. Säg till om fakturan inte har någon
effektavgift alls (då ska jag låta den vara avstängd i AXOS).

DE VÄRDEN AXOS BEHÖVER
1. Pris per kW och månad, högsäsong (kr/kW, INKLUSIVE moms).
2. Pris per kW och månad, övriga månader (kr/kW, inklusive moms). 0 om avgiften bara gäller högsäsong.
3. Vilka månader som är högsäsong (t.ex. november-mars).
4. Hur många toppar snittet räknas på (ofta 3 eller 5). Står det bara "högsta timmen i månaden" är det 1.
5. Räknas högst en topp per dygn? (ja/nej)
6. Räknas bara vardagar? (ja/nej)
7. Vilka timmar som räknas: från klockan och till klockan (t.ex. 7 och 19). Hela dygnet = 0 och 24.
8. Räknas natten bara till en del, och i så fall hur stor del kl 22-06? (t.ex. 0,5 = hälften. Annars 1.)
9. Mäts effekten per timme eller per kvart?

SVARA SÅ HÄR
A. En tabell: nummer, värde, var du hittade det (fakturarad eller text i prislistan).
B. En lista "OSÄKERT" med det jag ska kontrollera med nätbolaget.
C. Ett block "SKRIV IN SÅ HÄR" med exakt dessa rader, med decimalkomma:
   Pris per kW och månad (högsäsong): ...
   Pris per kW och månad (övriga månader): ...
   Månader med högsäsongspris: ...
   Antal toppar i snittet: ...
   Högst en topp per dygn: ja/nej
   Bara vardagar räknas: ja/nej
   Toppar räknas från klockan: ...
   Toppar räknas till klockan: ...
   Andel som räknas kl 22-06: ...
   Mätperiod: timme/kvart
D. En kontrollräkning: om mina tre högsta toppar en högsäsongsmånad var 6, 5 och 4 kW, vad blir effektavgiften
   den månaden enligt reglerna ovan? Visa uträkningen.
```

## Kontrollera själv
Jämför kontrollräkningen med en effektavgift på en tidigare faktura: med samma toppar ska det bli samma belopp. Skiljer det, fråga AI:n varför innan du skriver in värdena.
