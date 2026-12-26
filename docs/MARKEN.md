# Växelriktare som AXOS kan styra

**Testat på riktig hårdvara:** FoxESS via Modbus. FoxESS Cloud med en tidigare version.

**Byggt men inte provat på en riktig anläggning än** (3.4.0, rättat i 3.4.1): alla märken nedan. Drivrutinerna är skrivna efter källkoden till respektive Home Assistant-integration: hur den namnger sina entiteter och vad den skriver till växelriktaren. De är testade mot låtsasenheter som beter sig likadant, med slumpade dygn, avbrott, tysta fel och säkringsgränser (över 400 tester). Riktiga växelriktare kan bete sig annorlunda.

**Har du något av märkena?** Kör AXOS i skuggläge, slå på styrningen när du följer med, och hör av dig med diagnostikfilen. Då kan märket flyttas till "testat".

AXOS hittar entiteterna själv på slutet av entitets-id:t, så enhetens namn spelar ingen roll. Saknas något säger AXOS vad och vilken integration som behövs när du slår på Styr batteriet.

| Märke | Integration i Home Assistant | Laddning från nätet | Spara batteriet (håll) | Laddeffekt styrs |
|---|---|---|---|---|
| FoxESS (testat) | `foxess_modbus` | Force Charge med effekt | Self Use med lägsta nivå | Ja |
| FoxESS Cloud | FoxESS Cloud (AXOS egen) | Laddfönster | Lägsta nivå | Nej |
| Huawei SUN2000 + LUNA2000 | `huawei_solar` (wlcrs) | Tjänsten forcible_charge, 30 minuter åt gången | Maximum discharging power = 0 W | Ja |
| Sungrow SH | `sungrow_modbus` (mkaiser eller MHultman, samma entitetsnamn; RT-modellernas effektenhet ska bekräftas) | EMS-läge forced + charge med effekt | Forced + stop | Ja |
| SolarEdge med batteri | `solaredge_modbus_multi` | Remote Control: Charge from Solar Power and Grid, med Storage Charge Limit | Remote Control: Charge from Solar Power | Ja |
| GoodWe | `goodwe` (inbyggd) | Läget eco_charge | Urladdningsdjup (DoD) = 100 − nivå | Nej |
| SolaX Gen4–Gen6 | `solax_modbus` (wills106) | Fjärrstyrning: Enabled Battery Control med effekt | Enabled No Discharge | Ja |
| Deye / Sunsynk hybrid | `solarman` (davidrapan) | Time of Use: programmet som gäller nu får Grid, 100 % och effekt | Programmets nivå = nuvarande nivå | Ja |
| Victron ESS | `victron` (sfstar, Modbus) | ESS-läget KEEP_CHARGED | Största urladdningseffekt 0 W | Nej |
| Enphase IQ Battery | `enphase_envoy` (inbyggd, kräver IQ System Controller) | Charge from grid på och reservnivå 100 % | Reservnivå = nuvarande nivå | Nej |
| Tesla Powerwall | `teslemetry` (inbyggd, molnet) | Allow charging from grid på och reserv 100 % | Reserv = nuvarande nivå | Nej |
| sonnenBatterie | `sonnenbatterie` (weltmeyer) | Manuellt läge och charge_battery med effekt | Manuellt läge, 0 W | Ja |
| GivEnergy | GivTCP (britkat1980) | Force Charge 60 minuter åt gången med laddeffekt | Battery pause mode = PauseDischarge | Ja |

**Laddeffekten styrs inte** betyder att växelriktaren laddar med den effekt den själv väljer. Då laddar AXOS bara när hela batteriets effekt ryms under huvudsäkringen och effektavgiftens gräns, och annars inte alls. Ange batteriets verkliga maxeffekt i inställningarna.

**Säkerhet hos alla märken:** att lämna laddning och att sänka effekten går alltid före skrivskyddets intervall. AXOS kontrollerar 45 sekunder efter en skrivning att växelriktaren gjort det AXOS bad om (gäller väljare, tal och brytare). Huawei och sonnen styrs med tjänster som inte går att läsa tillbaka. Därför skickas laddkommandot om: var 20:e minut för Huawei (kommandot slutar också av sig självt efter 30 minuter) och var 10:e minut för sonnen. Huawei, SolarEdge och SolaX har dessutom en tidsgräns i själva växelriktaren: försvinner AXOS går växelriktaren tillbaka av sig själv.

**Skrivningar ett vanligt dygn** (laddning 00–04, spara batteriet 04–17, batteriet täcker huset 17–24), i testerna:

| Märke | Skrivningar |
|---|---|
| GoodWe, Victron, Tesla Powerwall | 4 |
| Enphase, GivEnergy, Sungrow | 5 |
| Deye/Sunsynk | 8 |
| SolaX | 9 (fjärrstyrningens register är gjorda för att skrivas ofta) |
| Huawei | 15 |
| SolarEdge | 24 (tidsgränsen förnyas en gång i timmen) |
| sonnen | 28 (börvärden i arbetsminnet, inte det beständiga minnet) |

**Inte byggt än:** Growatt, Sofar, Solis och AlphaESS (de har olika styrregister per modell i `solax_modbus`, och behöver en testare per modell), samt Fronius, SMA och Kostal, vars integrationer i Home Assistant inte kan styra batteriets laddning från nätet. Har du något av dem fungerar "Annan växelriktare" om din integration har en väljare för arbetsläge.

**Så hittar AXOS rätt enhet (3.4.1):** bara entiteter från den valda integrationen i Home Assistants register räknas, och alla måste höra till samma enhet. Har du två växelriktare, eller en annan integration med liknande namn, blandas de aldrig. Sedan 3.6.1 gissar AXOS inte heller: finns två kompletta växelriktare av samma märke vägrar AXOS styra tills du valt en under Konfigurera → Växelriktaren, och en entitet som en annan integration har registrerat används aldrig. Innan styrningen får slås på kontrolleras att alla lägen som behövs finns.

**Det AXOS ändrar ställs tillbaka:** brukarens egna värden sparas en gång, innan AXOS ändrar något, och finns kvar över omstarter (Huawei och Victron: urladdningseffekten, även "obegränsat"; Enphase och Tesla: reservnivån och om nätladdning var på). Deye: varje program AXOS har ändrat ställs tillbaka, inte bara det som gäller just nu.

**Kända begränsningar:**
- SolaX fjärrstyrning går inte att läsa tillbaka. Ignorerar växelriktaren kommandot märker laddvakten att batteriet inte laddar, efter en stund.
- Märken utan effektstyrning laddar med full effekt även när planen säger mindre. Planen räknas om var 15:e minut, och säkringen och effektavgiften skyddas, men energin per kvart blir inte exakt som planerat.
- Begär säkringsskyddet mindre än växelriktarens lägsta tillåtna laddeffekt laddar AXOS inte alls.

**Särskilda förbehåll:**
- **Deye/Sunsynk:** Time of Use måste vara på och programmens tider satta. AXOS ändrar bara programmet som gäller just nu.
- **Enphase:** på viss firmware tar gatewayen emot ändringar som batteriet sedan ignorerar, och Enlightens moln kan skriva över lokala ändringar.
- **Tesla:** kommandon går via Teslas moln och kan dröja.
- **GoodWe:** eco_charge laddar med full effekt. Urladdningsdjupet sparas i växelriktaren och skrivs bara när nivån ändras minst en procentenhet.
