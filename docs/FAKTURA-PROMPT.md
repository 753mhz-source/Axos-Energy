# Fyll i avgifterna med hjälp av en AI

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
