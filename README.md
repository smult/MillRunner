# MillRunner

Windows-program for å lage intervalløkter og løpe ruter på en tredemølle med Bluetooth FTMS
(laget for Master Fitness T95). Mens økta går vises et overlay øverst på skjermen, også over
Netflix eller YouTube i fullskjerm. Programmet het T95 Intervall til og med versjon 2.13.

![Fullskjermvisningen under et løp: kart, ghost, fart, kilometertider og høydeprofil](docs/skjermbilder/lopevisning.jpg)

## Skjermbilder

| | |
|---|---|
| ![Siden Økt](docs/skjermbilder/okt.png)<br>**Økt** – bygg intervalløkta steg for steg | ![Eksempeløkter](docs/skjermbilder/eksempler.png)<br>**Eksempler** – 18 ferdige økter |
| ![Siden Rute](docs/skjermbilder/rute.png)<br>**Rute** – kart og høydeprofil, mølla følger bakkene | ![Kjente løp](docs/skjermbilder/kjente-lop.png)<br>**Kjente løp** – løyper som følger med |
| ![Barnevisningen](docs/skjermbilder/barnevisning.jpg)<br>**Barnevisning** – stjerner i løypa og ghost å løpe mot | ![Ferdig](docs/skjermbilder/ferdig.jpg)<br>**I mål** – bestetid, stjerner og merker |
| ![Siden Familie](docs/skjermbilder/familie.png)<br>**Familie** – ukas tavle, felles reise og merker | ![Oppsummering](docs/skjermbilder/oppsummering.png)<br>**Etter økta** – send til Strava eller Garmin Connect |

![Overlayet: nedtelling, steget som går og varsel før neste steg](docs/skjermbilder/overlay.png)

**Overlayet** ligger over det du ellers ser på: nedtelling, steget som går, og varsel før neste steg.

Løperne og tallene i bildene er oppdiktet. Kart: © Kartverket. Bildene lages på nytt med
`tools/make_screenshots.py`.

## Bruk

Start `dist\MillRunner\MillRunner.exe`, eller kjør `MillRunner.pyw` med Python.

Skal programmet over på en annen PC, er det enkleste å kjøre `MillRunner-oppsett.exe` der. Da legger
programmet seg i startmenyen og blant installerte programmer (se [Installasjon](#installasjon)).
Vil du ikke installere noe, kopierer du `dist\MillRunner-enkeltfil.exe`. Den klarer seg alene.
`dist\MillRunner\MillRunner.exe` starter raskere, men virker bare når hele mappa `dist\MillRunner`
(med `_internal`) følger med.

Mens programmet starter, vises et oppstartsbilde med en linje som følger det som faktisk lastes
(Bluetooth, grensesnittet, vinduet, økta). Bildet kommer på skjermen pekeren står på, og
hovedvinduet åpnes på den samme skjermen. `--no-splash` starter uten bildet.

Menyen til venstre har fire sider: **Økt**, **Rute**, **Mølle** og **Innstillinger**. Feltet nederst
med mølle, testmodus og startknappen er alltid synlig. Knappen starter det som hører til siden du
står på: **Start økt** på Økt, **Start rute** på Rute.

**Lag økta (siden Økt)**
- **Eksempler** øverst til høyre har ferdige økter: 4 x 4 min, 10 x 1 min, 45/15, 30/30, pyramide,
  fartslek, 10 x 400 m, 8 x 800 m, 5 x 1000 m, terskeldrag, tempotur, bakkedrag, progressiv langtur
  og gå/løp for nybegynnere. Økta åpnes som en kopi som ikke er lagret noe sted, så du kan endre
  fartene til ditt eget nivå og lagre den som din egen. Fartene i eksemplene er bare forslag.
- Fyll inn navn, lengde (minutter eller meter), fart og eventuelt stigning i kortet til høyre,
  og trykk **Legg til steg**.
- Marker et steg i lista for å endre det. Endringene lagres i steget med en gang.
- Lengde i minutter kan skrives `5`, `5,5` eller `5:30`. For steg i meter regnes tiden ut fra farten.
- Bytter du mellom `min` og `m`, regnes lengden om ut fra farten (10 min i 10 km/t blir 1667 m).
- Fart og stigning kan også endres med − og +, eller pil opp og ned i feltet.
- **km/t eller min/km:** klikk på enheten ved siden av fartsfeltet (eller velg under Innstillinger)
  for å bytte. Tempo skrives `7:30` eller `7,5`, og − og + går i trinn på 5 sekunder. Valget gjelder
  økter, ruter og overlayet. Øktene lagres alltid i km/t, så ingenting endres i filene.
- Med bryteren for stigning av beholder mølla stigningen fra forrige steg.
- **Gjentakelser:** marker ett eller flere steg som ligger etter hverandre (Shift+klikk), og trykk
  **Gjenta markerte**. Antall ganger endres i kortet «Gjentakelse». Steg kan flyttes inn i en
  gjentakelse ved å markere et steg i den og trykke «Legg til steg». De kan flyttes ut med
  pilknappene over lista.
- Profilen viser fart (søyler) og stigning (gul linje øverst) over tid. Klikk på en søyle for å
  markere steget. Mens økta går viser en markør hvor langt du har kommet.
- Hurtigtaster: Ctrl+N, Ctrl+O, Ctrl+S, Ctrl+Shift+S, Ctrl+D (dupliser), Delete, Alt+pil opp/ned (flytt).
- Økter lagres som `.millrunner.json`. Økter lagret som `.t95.json` og det gamle tekstformatet (`.txt`)
  kan åpnes.

**Løp ei rute (siden Rute)**
- **Kjente løp** øverst til høyre har løypene til noen kjente løp, klare til å løpes med riktig
  høydeprofil (se [Kjente løp](#kjente-løp) lenger ned).
- **Hent fra Strava** viser rutene du har laget i Stravas ruteplanlegger, og laster den du velger rett inn
  med høyder. Se «Koble til Strava» under.
- **Åpne GPX** laster ei løype fra en GPX-fil (spor, rute eller veipunkter). Har fila høyder, brukes de.
  Slik kan du også bruke løyper fra Garmin Connect (åpne løypa der og velg «Eksporter til GPX»).
- **Tegn i kartet** lar deg klikke ruta punkt for punkt. Med **Følg vei og sti** finner programmet
  veien eller stien fra forrige punkt til det nye, og punktet flyttes inn på veien. Mens det letes,
  vises en stiplet linje. Finnes det ingen vei dit, brukes rett linje.
- Velg **Rett linje** når du vil utenom vei og sti, eller når stien ikke finnes i OpenStreetMap.
  Valget gjelder strekningene du tegner fra da av, så du kan blande.
- Ctrl+Z angrer siste punkt med hele strekningen dit. Ruta kan lagres med **Lagre GPX**.
- Mangler ruta høyder (tegnet rute, eller GPX uten høyde), hentes de fra Kartverket. Utenfor Norge
  brukes Open-Meteo, som er grovere.
- Kartet kan dras og zoomes med musehjulet. Velg mellom Kartverkets turkart og OpenStreetMap.
- Under kartet vises høydeprofilen, og den gule linja viser stigningen mølla får. Pek på profilen
  for å se høyde og stigning der, og hvor på kartet det er.
- I kortet «På mølla» velger du fart, høyeste stigning og hvor mye av bakkene som skal med
  (50, 75 eller 100 %).
- Når ruta kjøres, setter programmet farten én gang ved start. Etterpå styrer det bare stigningen,
  så du kan endre farten på mølla underveis. Distansen regnes ut fra farten mølla faktisk holder.
- Stigningen følger terrenget i biter på 100 meter og trinn på 0,5 % (eller det mølla støtter).
  Nedoverbakker kjøres som 0 %.
- Overlayet viser hvor langt du har kommet, stigningen nå, neste endring og en liten høydeprofil.
- Den siste ruta huskes til neste gang programmet startes.

**Fullskjerm og ghost (kortet «Under løpet» på siden Rute)**
- Velg **Fullskjerm** under Visning, så fyller ruta hele skjermen mens du løper: kartet med en prikk
  der du er, fartsmåler, tid og antatt sluttid, stigning nå og neste endring, høyde og høydemeter,
  kilometertider og høydeprofilen farget etter hvor bratt det er. Sender mølla puls og kalorier,
  vises de også. Med **Overlay** får du den lille stripa øverst som før.
- Du kan bytte underveis: **Fullskjerm** i feltet nederst eller F11 åpner visningen, og Esc lukker
  den. Løpet går videre uansett, og overlayet kommer tilbake når visningen lukkes.
- Flytter du musa, kommer det knapper øverst: **Følg meg** eller **Hele ruta** for kartet, valg av
  ghost, **Stopp** og **Lukk**. Tastene M (kart), G (ghost) og + og − (zoom) gjør det samme.
- **Ghost:** hvert løp av ei rute huskes. Neste gang du løper samme rute, kan du løpe mot **Forrige**
  løp eller det **Beste** (raskeste fullførte). Ghosten vises som et lite spøkelse i kartet og i
  høydeprofilen. Et eget felt viser hvor mange sekunder og meter du ligger foran eller bak, og
  kilometertidene sammenlignes med ghostens. I overlayet står det som en egen linje.
- Ruta kjennes igjen på selve løypa, ikke på navnet. Den finner derfor løpene igjen selv om ruta er
  lagret på nytt eller hentet en gang til. Samme løype motsatt vei regnes som ei annen rute.
- Løp kortere enn ett minutt eller 200 meter huskes ikke. Løp i testmodus huskes, men brukes bare
  som ghost i testmodus, så du kan prøve hvordan det virker uten å løpe.
- Løpene lagres i `%APPDATA%\MillRunner\lop`, i ei mappe per løper, med én fil per rute og de 30 siste
  løpene. Slett fila for å begynne på nytt.
- Mens en økt eller ei rute går, holder programmet PC-en våken, og skjermen på når fullskjerm vises.

**Gatebilder fra Google Street View (i fullskjerm)**
- Med **Gatebilde** på (kortet «Under løpet», knappen i fullskjerm eller tasten S) vises gatebildet
  der du er i ruta, sett i retningen du løper, midt i fullskjermvisningen. Bildet byttes etter
  hvert som du løper. Der Google ikke har bilder (de fleste stier og turveier), vises kartet.
- Du trenger din egen nøkkel fra Google Maps Platform. Slik skaffer du den:
  1. Gå til Google Cloud Console (**Åpne Google Cloud** under Innstillinger), lag et prosjekt og
     sett opp betaling. Google krever betalingskort selv om bruken holder seg innenfor det som er gratis.
  2. Slå på **Street View Static API** for prosjektet.
  3. Lag en **API-nøkkel**, og begrens den gjerne til Street View Static API.
  4. Lim nøkkelen inn under **Innstillinger → Gatebilder** og trykk **Test**.
- **Kostnad:** Google gir 10 000 bilder gratis hver måned, og tar deretter rundt 0,007 dollar per
  bilde. Programmet teller bildene det henter og stopper ved **Maks bilder per måned** (9 500 om du
  ikke endrer det), så det skal ikke komme noen regning. Tellingen gjelder bare denne PC-en: bruker
  du nøkkelen andre steder også, må du følge med i Google Cloud Console.
- Ei rute på 5 km bruker opptil 250 bilder med ett bilde hver 20. meter. **Nytt bilde hver** 10, 20
  eller 40 meter velges under Innstillinger. Oppslaget som sier om det finnes et bilde er gratis, og
  programmet henter ikke samme bilde om igjen for hvert punkt.
- Bildene lagres ikke på PC-en (Googles vilkår tillater ikke det), så de hentes på nytt hver gang.
  Nøkkelen lagres kryptert i `%APPDATA%\MillRunner\google.json`.
- I testmodus hentes det bare bilder når tempoet er ×5 eller lavere, så et raskt prøveløp ikke
  bruker opp kvoten.

**Løpere, rekorder og bestetider**
- Programmet kan ha flere løpere. Figuren nederst i menyen viser hvem som løper nå. Klikk på den
  for å bytte, lage en ny løper eller endre navn, figur og farge. Er det mer enn én løper, spør
  programmet **Hvem skal løpe?** når det starter.
- Hver løper har sine egne ruteløp (ghost og bestetid per rute), sine egne rekorder på øktene og
  sin egen fart, maks stigning og valg av ghost på siden Rute.
- Hver løper får opp si egen rute og si egen økt: de løperen brukte sist, vises når løperen velges.
  Ei rute som er tegnet i kartet, huskes for seg for hver løper. En løper som ikke har valgt rute
  eller økt ennå, beholder den som vises. Har økta endringer som ikke er lagret, spør programmet
  før den byttes ut. GPX-filene, øktfilene og rutene fra Strava er vanlige filer som alle løperne
  kan åpne.
- **Rekord på ei økt:** ei økt kjennes igjen på stegene (lengden på hvert steg), ikke på navnet
  eller farten. Øker du farten på stegene og fullfører, har du slått rekorden: lengre distanse når
  stegene går på tid, kortere tid når de går på meter. Rekorden står under navnet på økta. Økter der
  du hopper over en del, teller ikke.
- Ny rekord eller bestetid meldes når økta er ferdig. Løp i testmodus regnes bare med i testmodus.
- Sletter du en løper, slettes også løpene og rekordene til løperen. Løp fra før løperne kom, går
  til den første løperen.

**Stjerner, medaljer, merker og familien**
- **Stjerner:** det ligger en stjerne for hver hundrede meter. På rutene ser du dem i kartet i
  fullskjerm, og de plukkes når du passerer. Øktene gir også én stjerne per hundre meter.
- **Medaljer per rute:** hvert fullførte løp av ei rute gir medalje mot din egen bestetid. Gull for
  ny bestetid, sølv når du er inntil 5 % bak, ellers bronse. Det første løpet setter tiden og gir
  bronse. I fullskjerm står medaljen du ligger an til ved siden av antatt sluttid.
- **Merker:** 27 merker for blant annet første løp, 5 km i ett løp, 10 løp, tre dager på rad,
  antall forskjellige ruter, høydemeter og stjerner. Nye merker vises med konfetti i fullskjerm når
  ruta er ferdig, og ellers i meldingen etter økta.
- **Rekka:** flammen ved figuren din viser hvor mange uker på rad du har hatt minst to løp, og
  vokser for hver uke. Uka som går bryter ikke rekka før den er over.
- **Siden Familie** har tre deler:
  - **Ukas tavle** viser ukas kilometer for hver løper, rangert etter forbedring mot løperens eget
    snitt de fire ukene før. Den som forbedrer seg mest, leder, uansett hvor langt de andre løper.
  - **Felles reise** legger sammen alle kilometerne familien løper langs et løpemål: Oslo–Lillehammer,
    Oslo–Bergen, Norge på langs eller et dere lager selv (se under). Stedene underveis nås etter
    hvert. Avstandene er omtrentlige. **Start på nytt** lar reisen begynne fra start igjen uten å
    røre løpene.
  - **Merker** viser merkene og tallene til løperen som er valgt.
- **Løp mot en annen løpers ghost:** på siden Rute velger du under **Mot** hvem du løper mot. Da
  kan den ene få **forsprang** i meter: til deg (ghosten starter så langt bak startstreken) eller
  til ghosten. Medaljen måles fortsatt mot din egen bestetid.
- **Barnevisning** (siden Rute, eller **B** i fullskjerm): løperens egen figur i kartet, større
  stjerner og bare fire store tall: tid, stjerner, meter igjen og medaljen du ligger an til.
- Løp i testmodus gir stjerner og merker bare i testmodus, så du kan prøve alt uten å røre de
  ekte tallene.

**Egne løpemål**
- **Nytt løpemål** på siden Familie lager en reise mellom to steder dere velger selv, for eksempel
  hjemmefra til hytta eller til en by dere vil nå.
- Skriv **Fra** og **Til** og trykk **Foreslå etapper**. Programmet slår opp de to stedene, finner
  veien til fots mellom dem og deler den i like lange etapper med navnet på stedet der hver etappe
  slutter. Det tar omtrent ett sekund per sted.
- Antall etapper velges ut fra lengden: 2 på en kort tur, 4 på 60 km, 8 på 300 km og høyst 12.
  Skriv et tall i **Etapper** og trykk **Foreslå etapper** igjen hvis du vil ha flere eller færre.
- Alt kan rettes for hånd: stedsnavn, kilometer, **Legg til sted** og søppelbøtta for å fjerne et.
  Du kan også skrive hele reisen selv uten å bruke forslaget, da trengs ikke nett.
- Knappen med navnet på løpemålet bytter mellom dem. **Endre** åpner det som er valgt, også de
  innebygde, og der kan det slettes. Ett løpemål blir alltid stående.
- Når et nytt løpemål lagres og familien alt har kilometer på reisen, spør programmet om det nye
  skal begynne på null eller om kilometerne skal telle med.

**Løpsloggen: se og slett løp**
- **Løpslogg** på siden Familie viser alle løpene til løperen som er valgt, nyeste først: økter og
  ruter, også løp i testmodus og løp som ikke ble fullført. Bytt løper for å se en annens logg.
- Kryss av løpene du vil ha bort, og trykk **Slett**. **Velg testløp** og **Velg ufullførte**
  krysser av alle av det slaget på én gang.
- Et slettet løp fjernes både fra loggen og fra ghost-lageret. Rekorder, bestetider, merker,
  stjerner, rekka, tavla og den felles reisen regnes ut på nytt av løpene som står igjen. Medaljene
  på løpene som står igjen blir som de var.
- Filene med lagrede økter (FIT) og det som er sendt til Strava, røres ikke.

Kart og høyder hentes fra nettet (Kartverket, OpenStreetMap og Open-Meteo), så siden Rute trenger
internett første gang et område vises. Kartbitene mellomlagres i `%LOCALAPPDATA%\MillRunner`. Karttjenesten
ser hvilket område du ser på, og koordinatene til ruter uten høyder sendes til høydetjenesten.
Har du slått på gatebilder, sendes stedene langs ruta du løper til Google sammen med nøkkelen din.
Når du tegner med **Følg vei og sti**, sendes de to punktene strekningen går mellom til en rutetjeneste
som bygger på OpenStreetMap: først routing.openstreetmap.de (drevet av FOSSGIS), og brouter.de hvis
den ikke svarer. Begge er gratis og drives på dugnad, så programmet spør bare én gang per punkt du
setter. Vil du bruke en annen OSRM-tjener, legg adressen i `route_osrm_url` i
`%APPDATA%\MillRunner\settings.json` (for eksempel `https://din-tjener/route/v1/foot`).
Når du trykker **Foreslå etapper** for et løpemål, sendes de to stedsnavnene du skrev og punktene
der etappene slutter til Nominatim (stedsøket til OpenStreetMap), og start og mål sendes til den
samme rutetjenesten. Det skjer bare når du trykker på knappen, og høyst ett oppslag i sekundet.
Bruker du Strava, snakker programmet også med strava.com, og en økt sendes dit bare når du trykker
**Send til Strava**. Det sender ikke noe annet fra seg. Løpere, tidligere løp (ghost) og rekorder
ligger bare på PC-en.

**Koble til Strava (gjøres én gang)**
1. Trykk **Hent fra Strava** på siden Rute, og så **Åpne siden**. Da åpnes strava.com/settings/api.
2. Opprett en app der. Navn, kategori og nettsted kan være hva som helst. I feltet
   *Authorization Callback Domain* skriver du `localhost`.
3. Kopier *Client ID* og *Client Secret* fra siden og lim dem inn i MillRunner.
4. Trykk **Koble til Strava** og godkjenn i nettleseren. La hakene stå på: uten private ruter vises
   bare åpne ruter, og uten opplasting kan ikke økter sendes til Strava.

Etterpå holder det å trykke **Hent fra Strava** og velge rute. Lista kan søkes i, og viser løp, gange og
fotturer hvis du ikke velger «Alle». MillRunner leser ruter, og laster bare opp en økt når du selv trykker
**Send til Strava** etter økta. Nøklene lagres kryptert for Windows-brukeren din i
`%APPDATA%\MillRunner\strava.json`, og **Koble fra** sletter dem. Tilgangen kan også fjernes på strava.com
under Innstillinger → Mine apper.

**Kjør økta**
1. **Mølle:** trykk *Søk*, marker mølla og trykk *Test valgt mølle*. Rapporten viser om mølla tar
   imot styring av fart og stigning. Trykk så *Bruk valgt mølle*.
2. Trykk **Start økt**. Etter nedtellingen starter programmet mølla og styrer fart og stigning.
   Mange møller teller ned selv (3-2-1) og starter beltet på laveste fart. Programmet venter derfor
   til beltet går før det sender farten, sjekker at mølla følger etter, og sender på nytt hvis ikke.
   Følger den fortsatt ikke, står det i loggen på siden Mølle hva mølla svarte.
3. Overlayet er en liten stripe mellom skiftene. Det blir stort med nedtelling og farge
   (oransje ▲ når farten øker, blå ▼ når den går ned, gul for stigning) før hvert skifte.
4. **Neste del** (ved siden av Stopp) hopper over resten av delen som går, og går rett til neste
   i lista. Hurtigtasten **Ctrl+Alt+N** gjør det samme, også når et annet program ligger fremst.
   På den siste delen avslutter den økta. Gjelder økter, ikke ruter.
5. **Stopp** i programmet stopper mølla. Mølla sin egen stoppknapp og sikkerhetsnøkkel virker alltid.

**Nedtellingen:** de fleste møller teller ned selv (3-2-1) etter at de har fått Start. Programmet
sender derfor Start noen sekunder før sin egen nedtelling er ferdig, så beltet går omtrent idet den
når null. Hvor mange sekunder settes under Innstillinger → «Møllas egen nedtelling» (3 som
standard, 0 slår det av). Loggen på siden Mølle viser hvor lenge mølla faktisk brukte.

**Etter økta: Strava og Garmin Connect**
- Når en økt eller ei rute er ferdig (eller stoppet), lagres den som en FIT-fil i
  `Dokumenter\MillRunner\Aktiviteter`, med tid, distanse, fart og stigning. Økter får én runde per del,
  ruter får én runde per kilometer og posisjonene fra ruta. Etterpå kommer en dialog med valgene under.
- **Send til Strava** laster økta rett opp til Strava-kontoen din. Økter blir løp på mølle, ruter blir
  virtuelt løp med ruta på kartet. Når Strava har laget aktiviteten, åpner **Åpne på Strava** den i
  nettleseren. Hvem som ser aktiviteten, følger innstillingene dine på Strava.
- Er du ikke koblet til Strava ennå, står det **Koble til** der i stedet (se «Koble til Strava» over).
  Koblet du til før versjon 2.5, står det **Gi tilgang**: da godkjenner du én gang i nettleseren at
  MillRunner også får laste opp.
- Ble ikke økta sendt, for eksempel uten nett, ligger fila fortsatt i mappa (**Vis fila**) og kan
  lastes opp på strava.com.
- Garmin Connect tar ikke imot økter direkte fra andre programmer, så fila må importeres: trykk
  **Åpne importsiden**. Da åpnes importsiden i nettleseren og mappa med fila, og du drar fila inn.
  (I Garmin Connect ligger siden under Aktiviteter → Alle aktiviteter → Importer.)
- Fila har ikke puls. Løper du med klokke samtidig, får du to aktiviteter.
- Lagringen kan slås av under Innstillinger. Økter i testmodus lagres ikke.

Med **Testmodus uten mølle** kan du prøve økta og overlayet uten Bluetooth, også raskere enn sanntid
(velg tempo ved siden av bryteren).

**Innstillinger** har plassering og størrelse på overlayet, hvor lenge før et skifte varselet kommer,
nedtelling før start, møllas egen nedtelling, om vinduet skal minimeres under økta, om fart vises
som km/t eller min/km, og om økta skal lagres som FIT-fil. **Forhåndsvis overlay** kjører en
kort prøveøkt på et halvt minutt, så du ser hvordan det blir.

Innstillingene lagres i `%APPDATA%\MillRunner\settings.json`.

### Kjente løp

Løypene som følger med programmet (knappen **Kjente løp** på siden Rute):

| Løp | Lengde | Kilde |
|---|---|---|
| Oslo Maraton 2026 (maraton, halvmaraton og 10 km) | 42,7 / 21,4 / 10,2 km | Arrangørens GPX-filer, [oslomaraton.no](https://oslomaraton.no/loypa/) |
| Stockholm Marathon 2026 | 42,0 km | Arrangørens GPX-fil, [stockholmmarathon.se](https://stockholmmarathon.se/eng/eng-banan/) |
| Göteborgsvarvet 2026 (halvmaraton) | 21,0 km | Arrangørens GPX-fil, [goteborgsvarvet.se](https://www.goteborgsvarvet.se/en/track) |
| Midnight Sun Marathon 2026, Tromsø (maraton og halvmaraton) | 42,2 / 21,0 km | Arrangørens GPX-filer, [msm.no](https://msm.no/midnight-sun-marathon/loypekart-midnight-sun-marathon/) |
| Boston Marathon | 42,4 km | [OpenStreetMap](https://www.openstreetmap.org/relation/11680552) |
| Vienna City Marathon | 42,6 km | [OpenStreetMap](https://www.openstreetmap.org/relation/13196961) |

- Lengden er den GPX-fila gir, og kan avvike litt fra den offisielle distansen (fila er tegnet i et
  kart, løypa er målt med målehjul). Oslo Maraton er to runder av halvmaratonløypa.
- Høydene i arrangørenes filer er beholdt. Løypene fra OpenStreetMap har høyder fra Open-Meteo
  (Copernicus DEM), glattet fordi modellen er grov i bygater. Bruer og underganger kan bli feil.
- Når du åpner ei løype, legges en kopi i `%APPDATA%\MillRunner\kjente-lop`, og den huskes som
  løperens siste rute på vanlig måte. Ghost og bestetider virker som for andre ruter.
- MillRunner har ingen tilknytning til arrangørene. Løpsnavnene tilhører arrangørene og brukes bare
  for å si hvilken løype det er. Løypene fra OpenStreetMap er © OpenStreetMap-bidragsyterne og
  tilgjengelige under [ODbL](https://opendatacommons.org/licenses/odbl/).
- Andre løp: mange arrangører legger ut GPX-fil på løypesiden sin. Last den ned og bruk **Åpne GPX**.
- Filene lages av `tools/make_routes.py` fra kildefilene (adressene står i verktøyet). Når et løp
  legger om løypa, lastes den nye fila ned og verktøyet kjøres på nytt.

## Installasjon

`MillRunner-oppsett.exe` legger programmet inn som et vanlig Windows-program:

- Det installeres for deg som er logget inn, uten administratorrettigheter, i
  `%LOCALAPPDATA%\Programs\MillRunner`. Der kan programmet fortsatt oppdatere seg selv.
- Du får snarvei i startmenyen, og på skrivebordet hvis du krysser av for det.
- Programmet står i **Innstillinger → Apper → Installerte apper** (og i «Programmer og funksjoner»),
  og avinstalleres derfra. Løpere, løp, ruter og innstillinger i `%APPDATA%\MillRunner` blir liggende,
  så de er der fortsatt hvis du installerer igjen.
- En nyere `MillRunner-oppsett.exe` oppgraderer den som er installert. Det trengs sjelden: programmet
  oppdaterer seg selv som før, og retter da også versjonen i lista over installerte programmer.
- Oppsettprogrammet er ikke signert, så Windows SmartScreen kan advare første gang («Windows
  beskyttet PC-en din»). Velg **Mer informasjon → Kjør likevel**.
- Har du brukt enkeltfila eller mappa fra før, beholder du alt: dataene ligger på samme sted
  uansett hvordan programmet er startet. De gamle programfilene kan du slette selv.

## Oppdatering

Programmet ser etter ny versjon litt etter at det har startet (aldri mens en økt går). Finnes det
en, lastes den ned i bakgrunnen og kontrolleres mot størrelsen og sjekksummen GitHub oppgir. Så
spør programmet om det skal oppdatere nå (det lukkes og starter igjen med den nye versjonen) eller
senere (den nye versjonen legges på plass når du lukker programmet). Innstillinger, løpere og løp
røres ikke, og egne eller endrede eksempeløkter i programmappa blir stående.

- **Innstillinger → Oppdatering** viser versjonen du har, og har knappen **Se etter ny versjon**.
  Bryteren **Oppdater automatisk** slår av sjekken ved start.
- Sjekken er ett oppslag mot GitHub (`api.github.com`) etter siste utgivelse av
  [smult/MillRunner](https://github.com/smult/MillRunner/releases). Ingenting om deg eller løpene sendes med.
- Ligger programmet et sted du ikke kan skrive til (f.eks. under Program Files), sier programmet
  fra om den nye versjonen og åpner nedlastingssiden i stedet.
- Går byttet galt, blir programmet som før, og den versjonen prøves ikke på nytt av seg selv.
- Kjøres programmet fra kildekoden (`python -m millrunner`), sjekkes det ikke.

**Lage en ny utgivelse:** øk `__version__` i `millrunner/__init__.py`, kjør `.\build.ps1`, og lag en
utgivelse på GitHub med merket `v<versjon>` og filene `dist\MillRunner-enkeltfil.exe` og
`dist\MillRunner.zip` (navnene må være akkurat disse), og oppsettprogrammet `dist\MillRunner-oppsett.exe`:

```powershell
gh release create v2.16.0 dist\MillRunner-oppsett.exe dist\MillRunner-enkeltfil.exe dist\MillRunner.zip dist\T95-enkeltfil.exe dist\T95.zip --title "MillRunner 2.16.0" --notes "…"
```

Oppsettprogrammet lages av `build.ps1` når [Inno Setup 6](https://jrsoftware.org/isinfo.php) er
installert (`winget install JRSoftware.InnoSetup`). Oppdateringen i programmet bruker det ikke, bare
enkeltfila og zip-pakka, så det er til for dem som installerer for første gang.

`dist\T95-enkeltfil.exe` og `dist\T95.zip` er de samme filene under navnet programmet hadde før.
Utgavene 2.12 og 2.13 leter etter akkurat de navnene, så de må ligge ved utgivelsen så lenge det
finnes PC-er som ikke har kommet seg over på 2.14 eller nyere. Etter det kan de sløyfes.

### Navnebyttet fra T95 Intervall (2.14)

- En PC med 2.12 eller 2.13 oppdaterer seg selv som vanlig og er MillRunner etterpå. Selve
  programfila beholder navnet den hadde (`T95.exe` eller `T95-enkeltfil.exe`), så snarveier virker
  som før. Du kan gi den nytt navn selv, eller laste ned på nytt.
- Første gang MillRunner starter, flyttes det programmet har lagret til de nye mappene:
  `%APPDATA%\T95` til `%APPDATA%\MillRunner` (innstillinger, løpere, løp, ruter og nøkler),
  `%LOCALAPPDATA%\T95` til `%LOCALAPPDATA%\MillRunner` (kartbiter) og `Dokumenter\T95\Aktiviteter`
  til `Dokumenter\MillRunner\Aktiviteter`. Annet du selv har lagt i `Dokumenter\T95`, blir liggende.
- Ingenting flyttes oppå noe som finnes fra før. Er ei mappe i bruk akkurat da, brukes den der
  den ligger, og programmet prøver igjen neste gang det starter.
- Starter du en gammel utgave (2.13 eller eldre) etter flyttingen, finner den ikke løperne og
  løpene, og begynner på nytt i `%APPDATA%\T95`. Bruk den nye utgaven.

## Utvikling

Grensesnittet er skrevet i PySide6 (Qt 6) og tegner egne kontroller i mørk Windows 11-stil.

```powershell
python -m venv .venv
.venv\Scripts\pip install -r requirements-dev.txt
.venv\Scripts\python -m millrunner          # start programmet
.venv\Scripts\python -m unittest discover tests
.\build.ps1                                  # bygger dist\MillRunner\MillRunner.exe, pakka, enkeltfila og oppsettprogrammet
```

Oppstartsbildet lages fra `assets/MillRunner.jpg`. I det bildet er framdriftslinja, den lille løperen
og teksten malt inn; `tools/make_splash.py` fjerner dem og lagrer `assets/splash.jpg` og
`assets/splash-runner.png`, så programmet kan tegne en ekte linje på samme sted. Bytter du ut
bildet, kjør verktøyet på nytt (`build.ps1` gjør det også). Har det nye bildet linja et annet sted,
må målene øverst i `millrunner/ui/splash.py` rettes.

| Fil | Innhold |
|---|---|
| `millrunner/workout.py` | Økt-modell: steg, gjentakelser, lagring |
| `millrunner/editing.py` | Redigering av økta (legg til, flytt, gjenta …), uavhengig av grensesnittet |
| `millrunner/route.py` | Rute-modell: GPX, høydeprofil og planen med stigninger som mølla får |
| `millrunner/routing.py` | Vei og sti mellom to punkter: adresser til rutetjenestene og tolking av svarene |
| `millrunner/strava.py` | Strava: konto, kryptert lagring av nøkler, ruteliste, opplasting av økter |
| `millrunner/ghost.py` | Tidligere løp av samme rute (ghost): lagring, gjenkjenning av ruta, avstand til ghosten |
| `millrunner/live.py` | Tallene fullskjermvisningen viser: fart, stigning, høyde, kilometertider |
| `millrunner/awake.py` | Holder PC-en våken mens en økt går |
| `millrunner/street.py` | Gatebilder: adressene til Google, tolking av svarene, telling mot månedsgrensen |
| `millrunner/profiles.py` | Løperne og loggen over det de har løpt: rekorder og summer |
| `millrunner/game.py` | Leken: stjerner, medaljer, merker, rekker, familietavla og den felles reisen |
| `millrunner/places.py` | Forslag til løpemål: stedsøk, veien mellom to steder og stedsnavn underveis |
| `millrunner/examples.py` | Eksemplene som følger med: lista over økter og løypene til kjente løp |
| `millrunner/rename.py` | Navnebyttet fra T95 Intervall: flytter mappene og retter stiene i innstillingene |
| `millrunner/runlog.py` | Løpsloggen: alle løpene til en løper samlet, og sletting fra logg og ghost-lager |
| `millrunner/update.py` | Ny versjon: sjekk mot GitHub, nedlasting med kontroll, og byttet av programfilene |
| `millrunner/engine.py` | Kjører økta eller ruta og deler status med GUI og overlay |
| `millrunner/units.py` | Fart som km/t eller min/km: visning og innskriving |
| `millrunner/activity.py` | Den fullførte økta som FIT-fil (for Strava og Garmin Connect) |
| `millrunner/hotkey.py` | Hurtigtast som virker når et annet program ligger fremst |
| `millrunner/ftms.py` | Bluetooth FTMS: søk, test, styring av fart og stigning |
| `millrunner/overlay.py` | Overlay-vinduet (alltid øverst, klikk går gjennom) |
| `millrunner/app.py` | Hovedvinduet: siden Økt, feltet nederst, filer og kjøring |
| `millrunner/start.py` | Oppstarten: viser oppstartsbildet før resten av programmet lastes |
| `millrunner/installed.py` | Versjonen i Windows' liste over installerte programmer (etter egen oppdatering) |
| `millrunner/ui/theme.py` | Farger, skrift, ikoner og stilark |
| `millrunner/ui/widgets.py` | Egne kontroller: knapper, brytere, tallfelt, navigasjon, varsler |
| `millrunner/ui/splash.py` | Oppstartsbildet med framdriftslinja og løperen som følger den |
| `millrunner/ui/chart.py` | Profilen (fart og stigning over tid) |
| `millrunner/ui/steplist.py` | Lista over steg og gjentakelser |
| `millrunner/ui/pages.py` | Sidene Mølle og Innstillinger |
| `millrunner/ui/routepage.py` | Siden Rute: åpne og lagre GPX, tegne i kartet langs vei og sti, hente høyder |
| `millrunner/ui/mapview.py` | Kartet (kartbiter fra Kartverket eller OpenStreetMap) |
| `millrunner/ui/runview.py` | Fullskjermvisningen av ruta mens den løpes |
| `millrunner/ui/streetview.py` | Henter gatebilder langs ruta underveis |
| `millrunner/ui/profiledialog.py` | «Hvem skal løpe?», figuren i menyen og dialogen for å endre en løper |
| `millrunner/ui/familypage.py` | Siden Familie: ukas tavle, felles reise og merker |
| `millrunner/ui/logdialog.py` | Dialogen «Løpslogg»: velg og slett løp |
| `millrunner/ui/journeydialog.py` | Dialogen «Nytt løpemål»: forslag til etapper, og retting for hånd |
| `millrunner/ui/fun.py` | Tegning av stjerner, medaljer, flammen og konfetti |
| `millrunner/ui/elevation.py` | Høydeprofilen med stigningen mølla får |
| `millrunner/ui/stravadialog.py` | Dialogen «Hent fra Strava» og samtalen med Strava |
| `millrunner/ui/summary.py` | Dialogen etter økta: send til Strava, importer i Garmin Connect |
| `millrunner/ui/dialogs.py` | Spørsmål som legger seg over vinduet |
| `millrunner/ui/pickdialog.py` | Velgeren for eksempeløkter og kjente løp |
| `tools/make_icon.py` | Lager programikonet `assets/millrunner.ico` |
| `tools/make_routes.py` | Lager løypene i `eksempler/ruter` fra arrangørenes GPX-filer og OpenStreetMap |
| `tools/make_screenshots.py` | Lager skjermbildene i `docs/skjermbilder` fra programmets egne vinduer, med oppdiktede løpere |
| `tools/make_splash.py` | Lager oppstartsbildet og bildet i oppsettprogrammet fra `assets/MillRunner.jpg` |
| `installer/MillRunner.iss` | Oppsettprogrammet (Inno Setup): filer, snarveier, avinstallering |
| `tools/mill_test.py` | Diagnoseverktøy for kommandolinja (scan, inspect, control) |
| `tools/old_names.py` | Lager utgivelsesfilene med det gamle navnet (for utgavene 2.12 og 2.13) |
