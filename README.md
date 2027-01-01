# NHL – szanse zawodników na gol, asystę, punkt i strzały

Skrypt pobiera mecze NHL z wybranego dnia i oblicza dla każdego zawodnika z pola (bez bramkarzy):

- **Gol** – szansa na co najmniej 1 gola
- **Asysta** – szansa na co najmniej 1 asystę
- **Punkt (G+A)** – szansa na co najmniej 1 punkt, a także na 2 lub więcej
- **Strzały** – oczekiwana liczba strzałów celnych oraz szanse na 2+, 3+ i 4+

Przy każdej szansie podany jest **kurs fair** (1 / szansa), który można porównać z kursem bukmachera.

Dane pochodzą z oficjalnego, darmowego API NHL (to samo źródło, z którego korzysta Yahoo). Klucz API nie jest potrzebny.

Osobna strona **Bonusy ELC** (przycisk w prawym górnym rogu raportu) pokazuje młodych zawodników na kontraktach wejściowych i szansę, że do końca sezonu osiągną progi bonusów „A”. Opis jest w sekcji „Bonusy ELC” niżej.

## Bonusy ELC

Dla każdego zawodnika model symuluje 10 000 razy resztę sezonu. Bierze pod uwagę liczbę pozostałych meczów drużyny, dotychczasowy udział zawodnika w meczach, jego tempo G/A (z niepewnością) i oczekiwany czas gry. Wynik to szansa na każdy próg statystyczny:

| | Gole | Asysty | Punkty | PKT na mecz (min. 42 mecze) |
|---|---|---|---|---|
| Napastnik | 20 | 35 | 60 | 0,73 |
| Obrońca | 10 | 25 | 40 | 0,49 |

Dodatkowo strona pokazuje bieżące miejsce zawodnika w drużynie pod względem czasu gry (próg: top 6 napastników albo top 4 obrońców) i w +/- (top 3). Po kliknięciu **Szczegóły** widać, ile zawodnikowi brakuje do każdego progu, jakie tempo na mecz jest do tego potrzebne i jakie tempo ma obecnie.

**Kto jest na ELC?** API NHL nie zawiera kontraktów, dlatego są dwa źródła:

- **kandydaci** są wybierani automatycznie: wiek do 24 lat i najwyżej 2 wcześniejsze sezony z co najmniej 10 meczami w NHL. To przybliżenie, więc kontrakt sprawdź na PuckPedii.
- **z listy** to zawodnicy wpisani przez ciebie do pliku **`elc.csv`** w repozytorium. Tylko dla nich strona zna kwotę bonusu, pokazuje oczekiwaną wartość w $ i działa filtr „Bonus ≥ 150k $”.

### Jak uzupełnić elc.csv (w przeglądarce)

1. W repozytorium kliknij plik **elc.csv**, a potem ikonę ołówka (**Edit this file**).
2. Pod nagłówkiem dopisuj zawodników, jeden w linii. Imię i nazwisko podaj tak, jak w raporcie, a kwotę bonusu za jeden próg weź z PuckPedii:
   ```
   zawodnik;bonus_za_prog_usd;uwagi
   Jan Kowalski;150000;
   Piotr Nowak;$212,500;
   Adam Zieliński;150k;ostatni rok ELC
   ```
   Kwotę można zapisać jako `150000`, `$150,000` albo `150k`. Kolumna uwag jest opcjonalna.
3. Kliknij **Commit changes**. Zmiana pojawi się na stronie przy następnym przebiegu automatu albo od razu po ręcznym **Run workflow**.

Zawodnik z listy, który nie jest w tej chwili w składzie drużyny NHL (np. został zesłany do AHL), nie pojawi się na stronie, dopóki nie wróci do składu.

Czego model nie liczy: progów przyznawanych w głosowaniu (All-Rookie Team, All-Star, nagrody) ani bonusów „B” (top 10 ligi).

## Wersja online (GitHub Pages) – zalecana

Strona sama aktualizuje się codziennie przez GitHub Actions. Nic nie trzeba instalować.

1. Na github.com utwórz nowe **publiczne** repozytorium, np. `nhl-model`. GitHub Pages za darmo działa tylko dla repozytoriów publicznych.
2. Wgraj **całą zawartość** tego folderu (**Add file → Upload files**, przeciągnij wszystko). Folder `.github` jest ukryty, więc w Windows włącz pokazywanie ukrytych plików albo utwórz plik ręcznie: **Add file → Create new file**, nazwa `.github/workflows/raport.yml`, i wklej treść.
3. W **Settings → Pages** ustaw: Source = **Deploy from a branch**, Branch = **main**, folder **/docs**, i kliknij Save.
4. W **Settings → Actions → General → Workflow permissions** zaznacz **Read and write permissions** i kliknij Save.
5. W zakładce **Actions** wybierz „Raport NHL”, kliknij **Run workflow** i zostaw pole daty puste. Pierwszy przebieg trwa 5–15 minut, następne około minuty.
6. Strona będzie pod adresem `https://TWOJA-NAZWA.github.io/nhl-model/`.

Od tej chwili raport aktualizuje się automatycznie **dwa razy dziennie**: około **11:00** i **18:00** czasu polskiego (latem 12:00 i 19:00). Wieczorna aktualizacja wyłapuje zmiany w składach po porannych treningach. Godziny zmienisz w `.github/workflows/raport.yml`; podaje się je w czasie UTC.

Na stronie:

- przełącznik **dnia** w prawym górnym rogu pokazuje archiwum wszystkich poprzednich raportów,
- przycisk **CSV** pobiera dane do Excela,
- raport dla dowolnej daty wygenerujesz przez **Run workflow**, wpisując datę w polu.

Jeśli przebieg w Actions skończy się błędem, otwórz go, skopiuj czerwony komunikat i wklej mi go.

## Wersja lokalna – instalacja (raz)

1. Zainstaluj Pythona 3.10 lub nowszego z python.org. Przy instalacji zaznacz **„Add Python to PATH”**.
2. Rozpakuj folder, otwórz w nim wiersz poleceń i wpisz:
   ```
   pip install -r requirements.txt
   ```

## Codzienne użycie

Dwuklik na **`uruchom.bat`** albo w wierszu poleceń:

```
python nhl_model.py                     # mecze z dzisiejszej daty (data polska)
python nhl_model.py --date 2026-10-25   # konkretny dzień
```

Raport otworzy się w przeglądarce. Pliki trafiają do folderu `raporty`:

- `nhl_RRRR-MM-DD.html` – interaktywna tabela z zakładkami Gole / Asysty / Punkty / Strzały, filtrami meczu, drużyny i pozycji, progiem minimalnej szansy oraz sortowaniem po kliknięciu w nagłówek
- `nhl_RRRR-MM-DD.csv` – te same dane do Excela (separator `;`, przecinek dziesiętny)

**Uwaga do daty:** mecze NHL zaczynają się wieczorem i w nocy czasu polskiego. Uruchomienie 25.10 o 10:00 pokaże mecze z 25.10 (amerykańskiej daty), czyli te, które zaczną się wieczorem 25.10 i w nocy na 26.10.

Pierwsze uruchomienie trwa kilka minut, bo pobiera historię około 300–500 zawodników z 4 sezonów. Kolejne uruchomienia są szybkie: zakończone sezony zapisują się na stałe w folderze `cache`, a bieżący odświeża się co 6 godzin.

## Automatyczne uruchamianie (Windows)

1. Otwórz **Harmonogram zadań**, a w nim wybierz **Utwórz zadanie podstawowe**.
2. Ustaw wyzwalacz **Codziennie**, np. o 18:00.
3. Jako akcję wybierz **Uruchom program** i wskaż `uruchom.bat`. W polu „Rozpocznij w” podaj folder z modelem.

## Jak liczony jest model

Liczba goli, asyst czy strzałów zawodnika w meczu jest modelowana rozkładem Poissona. Oczekiwana liczba zdarzeń λ to iloczyn pięciu składników:

| Składnik | Jak liczony |
|---|---|
| Tempo na 60 min | bieżący sezon oraz 3 poprzednie z wagami 1,00 / 0,70 / 0,45 / 0,30; ostatnie 10 meczów ×1,5; wygładzanie 250 „wirtualnymi” minutami średniego gracza na tej pozycji, żeby mała próba nie dawała absurdów |
| Czas na lodzie | 60% średnia z ostatnich 10 meczów, 40% średnia ważona |
| Obrona rywala | gole tracone (dla G/A/PKT) lub strzały dopuszczane (dla SOG) na tle średniej ligi; na początku sezonu mieszane z poprzednim sezonem |
| Dom / wyjazd | ×1,03 / ×0,97 |
| H2H | wyniki zawodnika przeciw temu rywalowi z bieżącego i 5 poprzednich sezonów w porównaniu z tym, czego model by oczekiwał; mocno wygładzone i ograniczone do 0,80–1,25, bo to zwykle tylko kilka meczów |

Szansa na co najmniej jedno zdarzenie wynosi P(≥1) = 1 − e^(−λ).

Wszystkie parametry są na górze pliku `nhl_model.py` (sekcja „parametry modelu”), więc możesz je zmieniać.

## Serie, miesiące i pech/fart

- **Gole liczone ze strzałów.** Model liczy tempo goli w 70% jako strzały na 60 min × skuteczność z kariery (wygładzoną), a w 30% z samych goli. Zawodnik w „suszy”, który nadal dużo strzela, dostaje przez to uczciwie wyższą szansę.
- **Pech/fart** (zakładka Gole): gole z ostatnich 15 meczów minus gole oczekiwane z liczby strzałów.
- **Seria bez G / A / PKT** razem z rekordem z dostępnej historii.
- **Miesiące w karierze** (w rozwiniętej linii zawodnika): G–A w każdym miesiącu każdego sezonu. Miesiące 0–0 są zaznaczone na czerwono.

Serie i miesiące są tylko **podglądem** i nie zmieniają procentów. Czy na „przełamanie serii” warto grać, rozstrzyga backtest (niżej): pokazuje, czy zawodnicy po serii zer trafiają częściej, niż przewidział model.

## Bramkarze

Oficjalne API NHL nie podaje potwierdzonego bramkarza przed meczem. Model go więc **przewiduje**: wybiera tego, kto bronił najczęściej w ostatnich 10 meczach, a przy meczu dzień po dniu (back-to-back), gdy pierwszy bramkarz grał wczoraj, zmiennika. Siła bramkarza to skuteczność obron z 3 sezonów, wygładzona do średniej. Model zastępuje nią „średniego” bramkarza drużyny w obronie rywala. Wpływa to na gole, asysty i punkty, ale nie na liczbę strzałów.

W raporcie, w pasku **🥅 Bramkarze** u góry, możesz zmienić bramkarza każdej drużyny. Procenty przeliczają się wtedy od razu w przeglądarce, także w zakładce Typy dnia. Wybór zapamiętuje się w twojej przeglądarce na dany dzień. Potwierdzenia bramkarzy pojawiają się zwykle około 17–19 czasu polskiego, w serwisach typu Daily Faceoff i u dziennikarzy przy drużynach.

W backteście model używa bramkarza, który faktycznie bronił w danym meczu.

## Okazje: urodziny i jubileusze

Zakładka **🎂 Okazje** pokazuje dwie rzeczy.

**Urodziny dziś.** Oprócz meczów w sam dzień urodzin pokazujemy **okolice urodzin**, czyli mecze z dnia przed i z dnia po, z oznaczeniem dnia. To zawodnicy z dzisiejszych meczów, którzy dziś obchodzą urodziny. Przy każdym widać wiek i historię wszystkich jego meczów NHL w dniu urodzin, z całej kariery (sezon zasadniczy i play-off): gole, asysty, mecze z golem i z punktem oraz hat-tricki 🎩. Są też średnie na mecz w urodziny w porównaniu z całą karierą i dzisiejsze szanse z modelu. Zawodnicy, którzy dziś raczej nie zagrają (np. bez meczów w sezonie), są w osobnej, krótkiej linijce. Niżej jest lista urodzin w najbliższych 7 dniach dla wszystkich drużyn NHL. Przy każdym zawodniku widać, czy jego drużyna gra w dniu urodzin, z kim i o której u nas, oraz jak mu szło w urodziny wcześniej. Dzień urodzin liczymy według daty meczu w Ameryce. Mecz z poniedziałku w USA zaczyna się u nas zwykle we wtorek w nocy.

**Jubileusze w zasięgu.** Dorobek kariery liczymy w sezonie zasadniczym, bo tak liczy NHL. Lista obejmuje 100., 200.… mecz w NHL oraz przypadki, gdy do okrągłej liczby (1., 100., 200.…) brakuje najwyżej 2 goli, 1 asysty albo 2 punktów. Szansa obok to prawdopodobieństwo, że zawodnik zdobędzie dziś tyle, ile brakuje. Liczymy ją z tego samego modelu, np. przy 2 brakujących golach to szansa na 2+ gole.

**Rewanż ⚔️, czyli mecz przeciw byłej drużynie.** Za byłą drużynę liczymy klub, w którym zawodnik rozegrał co najmniej 10 meczów w ostatnich 6 sezonach. Przy każdym zawodniku widać:
- ile meczów i punktów zrobił w tamtym klubie i ile dni temu odszedł,
- jak mu szło przeciw nim po odejściu,
- czy to **pierwszy mecz przeciw byłej drużynie** i czy **pierwszy powrót do ich hali**.

Pokazujemy tylko mecze **do roku po odejściu z klubu**, bo później była drużyna to zwykły rywal. Na górze listy jest **pierwszy mecz po transferze 🔥**, a niżej kolejne „rewanże” w tym samym roku ⚔️. Backtest w sekcji REWANŻ nadal porównuje wszystkie grupy, łącznie z meczami po ponad roku, żeby było widać, czy ta granica ma sens.

**Mecz w rodzinnych stronach 🏡.** Zawodnik gra jako gość w hali najwyżej 50 km od miejsca urodzenia, więc na trybunach są rodzina i znajomi. Do 20 km to „rodzinne miasto”, 20–50 km to „blisko domu”. Liczymy też przez granicę, np. St. Catharines – Buffalo czy Windsor – Detroit. Przy zawodniku widać pełną historię jego meczów w tej hali z całej kariery: gole, asysty, mecze z punktem, średnią na mecz w porównaniu z karierą i listę meczów.

Miejsce urodzenia bierzemy ze składów NHL. Współrzędne miejscowości są w pliku `places_na.json`, zbudowanym z GeoNames (CC BY 4.0) przez `tools/build_places.py`. Hale są w pliku `arenas.py`.

Przy każdym jubileuszu jest rozwijana historia **poprzednich jubileuszy tego samego rodzaju** z całej kariery (sezon zasadniczy):
- **Okrągły mecz (np. 700.).** Jak grał w swoim 100., 200., … 600. meczu: data, rywal, gole, asysty, strzały, liczba meczów z punktem i średnia na mecz w porównaniu z karierą.
- **Okrągły gol, asysta lub punkt.** Kiedy i z kim padł 1., 100., 200.… Ile meczów „czekał” od chwili, gdy brakowało mu tyle, ile dziś, do samego jubileuszu, w porównaniu z tym, ile powinno to trwać przy jego średniej. Tak widać, czy przy okrągłych liczbach się zacinał.

Odznaki ⚔️, 🏡, 🎂 i 🏁 pojawiają się też na kartach zawodników, w Typach dnia i w oknie zawodnika.

Urodziny, rewanże i jubileusze **nie zmieniają procentów modelu**. Czy w takich meczach zawodnicy trafiają częściej, niż przewiduje model, sprawdza backtest w sekcjach *URODZINY*, *REWANŻ* i *RODZINNE STRONY* w wynikach. Dopóki backtest tego nie pokaże, traktuj to jako ciekawostkę. Rynek lubi takie historie, więc kurs bywa przez nie raczej niższy.

## Przewagi (power play) ⚡

To nie ciekawostka, tylko realny czynnik: rola w przewadze mocno zmienia szanse na punkt. Minuty w przewadze z ostatnich meczów bierzemy z oficjalnego API statystyk NHL (raport „powerplay”). Zawodnik jest w **PP1**, gdy w danym meczu ma co najmniej 60% czasu przewag swojej drużyny.

- Odznaki: **⚡ PP1**, **⬆ awans do PP1** (PP1 w 2 ostatnich meczach, wcześniej nie) i **⬇ wypadł z PP1**.
- W Typach dnia jest sekcja **⚡ Przewagi – zmiany ról** oraz lista **PP1 przeciw słabym osłabieniom**, czyli rywali z ostatniej ósemki ligi w skuteczności gry w osłabieniu (PK).
- W oknie zawodnika jest wykres minut w przewadze z ostatnich meczów, jego dorobek w przewagach (gole i punkty w sezonie, udział w punktach, ostatnie 10 meczów), skuteczność osłabień rywala i przewag jego drużyny.
- Awans do PP1 i słabe osłabienia rywala liczą się jako argument „za” w Typach dnia, a wypadnięcie z PP1 jako „uważaj”.

Procent modelu jeszcze nie uwzględnia zmiany roli. Przy awansie realna szansa może być wyższa, a przy spadku niższa. Jeśli API statystyk się zmieni albo nie odpowie, sekcja po prostu się nie pokaże, a raport działa dalej.

## Zmęczenie i terminarz 😮‍💨

Z terminarza każdej drużyny (API NHL) liczymy przed meczem:
- dni odpoczynku i mecz dzień po dniu (**B2B**),
- 3 mecze w 4 dni oraz 4 w 6,
- podróż od poprzedniego meczu w km i zmianę stref czasowych,
- który to mecz z rzędu na wyjeździe albo pierwszy mecz u siebie po długim wyjeździe,
- godzinę startu czasu lokalnego (wczesne mecze).

W Typach dnia jest sekcja **„Zmęczenie i terminarz”** z obiema drużynami obok siebie i z tym, kto ma przewagę wypoczynku. Na kartach są odznaki **😮‍💨 B2B**, **😮‍💨 3 w 4 dni** i **rywal B2B**. W oknie zawodnika jest pełny opis dla obu drużyn. Zmęczenie rywala liczy się jako argument „za”, a własne jako „uważaj”.

Procenty modelu tego nie uwzględniają. Ile to zmienia, sprawdza backtest w sekcji *ZMĘCZENIE*: drużyna B2B, 3 w 4 dni, rywal B2B i kombinacje. Jeśli efekt wyjdzie wyraźny, można go dodać do modelu jako poprawkę.

## Hala i wysokość 🏟️ ⛰️

**Efekt hali na strzały (jest już w modelu).** Strzały celne liczą ręcznie statystycy w każdej hali i w jednych wpisuje się ich więcej, w innych mniej. Dla każdej hali porównujemy łączną liczbę strzałów w meczach gospodarza u siebie i na wyjeździe, z 3 ostatnich sezonów i bieżącego. Wynik normalizujemy do średniej ligi i przy małej próbie ściągamy do 1,00. Dane pochodzą z wyników dnia w API NHL (`rink.py`).

Szansa na strzały zawodnika jest poprawiona o halę dzisiejszego meczu względem hal, w których zwykle gra. Na gole i punkty ta poprawka nie wpływa, bo to różnica w liczeniu strzałów, a nie w grze. W backteście bierzemy tylko sezony sprzed danego dnia, więc model nie zagląda w przyszłość.

**Wysokość.** Denver (COL, 1609 m) i Salt Lake City (UTA, 1288 m): goście grają w rzadszym powietrzu. Pokazujemy to w opisie zmęczenia, odznaką ⛰️ i jako argument w Typach dnia. Nie zmienia to procentów.

W Typach dnia jest sekcja **„Hala i wysokość”** z najmocniejszymi typami na 3+ SOG w halach, które liczą strzały hojnie. Backtest ma sekcje *WYSOKOŚĆ* i *EFEKT HALI*, która sprawdza, czy poprawka hali trafia.

## Tabela i motywacja 📊 (osobna zakładka)

Zakładka **📊 Tabela** pokazuje sytuację drużyn przed dzisiejszymi meczami. Dane pochodzą z tabeli NHL na dany dzień i z terminarzy drużyn (`motivation.py`).

- **Mecze dnia – stawka.** Przy każdym meczu widać obie drużyny: miejsce w dywizji i konferencji, punkty nad albo pod kreską playoff, mecze w zapasie, ile meczów zostało, ostatnie 10 meczów, serię i bilans bramek. Do tego oznaczenia:
  - **🔥 mecz za 4 punkty**: obie drużyny tuż przy kresce, blisko siebie w tabeli,
  - mecz dywizyjny albo w konferencji,
  - **bilans sezonu** między drużynami i liczba spotkań do końca,
  - link do H2H drużyn z 20 sezonów.
- **Wyścig o playoff.** Obie konferencje z oznaczeniem miejsc w playoff: A1–A3 itd. oraz dzikie karty WC1 i WC2.
- **Szanse na playoff (liczone przy każdym raporcie).** Przy każdym raporcie robimy symulację Monte Carlo reszty sezonu (`playoff_sim.py`, 10 000 symulacji). Siła drużyny to pół na pół bilans bramek (wzór pitagorejski) i procent punktów, ściągnięte do średniej przy małej liczbie meczów, z losową niepewnością. Każdy pozostały mecz liczymy metodą log5 z przewagą lodowiska i dogrywkami (przegrany po dogrywce dostaje 1 pkt). Kwalifikacja jak w NHL: 3 najlepsze w dywizji + 2 dzikie karty, przy remisie decydują zwycięstwa w regulaminowym czasie. W tabeli widać szansę na playoff, zmianę od wczoraj i od tygodnia, wykres z 30 dni, szansę na wygranie dywizji i prognozę punktów (przedział 10–90%). Historia jest w `docs/playoff_odds.json`.
- **Historia klubów i jubileusze.** Dane pochodzą z drabinek playoff NHL od 1980 r. (`history.py`, zapisują się na stałe). Przy każdej drużynie z dzisiejszych meczów widać:
  - jej playoff w ostatnich 10 latach (R1/R2, KF = finał konferencji, F = finał, 🏆),
  - wynik ostatniego playoff,
  - serie: w playoff nieprzerwanie od…, bez playoff od…, mistrz albo finał kilka razy z rzędu,
  - „nigdy nie wygrali serii”, ostatnią wygraną serię i ostatni Puchar Stanleya,
  - jubileusz klubu, np. 100-lecie Rangers, Black Hawks i Red Wings w NHL (od 1926).

  Przy meczu pokazujemy też wydarzenia specjalne podane przez NHL (Winter Classic, Stadium Series, Global Series). Pełna tabela „Historia playoff klubów” obejmuje wszystkie 32 drużyny.
- **Loteria draftu.** 16 drużyn spoza playoff od najgorszej, z szansą w 1. losowaniu. W NHL losuje się tylko 1. i 2. wybór, drużyna może awansować najwyżej o 10 miejsc, a wygrać loterię najwyżej 2 razy w 5 lat.
- **Etykiety drużyn:** 🎯 walczy o playoff (±4 pkt od kreski), ✅ spokojnie albo awans zapewniony, 😴 awans pewny w końcówce (ostatnie 10 meczów, czyli ryzyko odpoczynku gwiazd), 📉 bez szans (8+ pkt straty i ≤ 30 meczów do końca, czyli ryzyko tankowania), ❌ wyeliminowani.
- **Zawodnicy – kąty z tabeli:**
  - zawodnicy drużyn bez szans, którym rosną minuty albo którzy awansowali do PP1, bo po wyprzedaży weteranów młodsi grają więcej,
  - gwiazdy drużyn z pewnym awansem w końcówce, czyli ryzyko odpoczynku,
  - zawodnicy grający przeciw drużynom bez szans.

W Typach dnia „rywal bez szans” liczy się jako argument „za”, a „pewny playoff w końcówce” jako „uważaj”. Procenty modelu się nie zmieniają. Backtest w sekcji *MOTYWACJA* sprawdza, czy zawodnicy w tych sytuacjach trafiają inaczej, niż przewiduje model. W grudniu to głównie tło, a prawdziwe znaczenie ma od lutego i marca.

## Gwiazdy ⭐ (osobna zakładka)

Dane pochodzą z API statystyk NHL (`stars.py`): sezon, suma kariery i bramkarze. Prognoza na koniec sezonu to obecne tempo × pozostałe mecze drużyny (sezon ma 84 mecze) × odsetek meczów, które zawodnik gra.

- **Pościg za rekordami sezonu:** punkty (215, Gretzky), gole (92), asysty (163), punkty i gole obrońcy (139 Orr, 48 Coffey), punkty i gole debiutanta (132 i 76, Selänne), zwycięstwa bramkarza (48, Brodeur i Holtby), shutouty (15 w erze nowożytnej, 22 wszech czasów). Przy każdym rekordzie: lider, tempo i pasek postępu. Do tego wykres punktów lidera narastająco w porównaniu z Gretzkym w sezonie 1985/86.
- **Serie z punktem** zawodników grających dziś, na tle rekordu 51 meczów.
- **Rekordy kariery w zasięgu:** zawodnicy z dzisiejszych meczów, którzy idą na swój najlepszy sezon w NHL w punktach, golach albo asystach. Warunek: co najmniej 2 wcześniejsze sezony i 10+ meczów w tym sezonie. Status: 🚀 już pobił rekord kariery / w tempie / blisko. W oknie zawodnika jest tabela „Rekordy kariery w sezonie”: najlepszy sezon w każdej kategorii, ten sezon, tempo na 84 mecze i ile brakuje do pobicia. Na karcie zawodnika pojawia się odznaka 🚀.
- **Mega serie – czy mają pokrycie?** Serie zawodników grających dziś: punkt 5+, asysta 5+, gol 3+ meczów z rzędu. Przy każdej serii sprawdzamy, czy tłumaczą ją rola i okoliczności: wysoka szansa z modelu, PP1 i udział punktów z przewag, mocna drużyna, dużo minut, rywal bez szans albo w B2B. Patrzymy też na sygnały ostrzegawcze: spadek minut, wypadnięcie z PP1, gole ponad strzały, czyli szczęście. Etykiety: ✅ seria z pokryciem / 🟡 częściowe / ⚠️ seria na fali. Do tego szansa na kontynuację dziś i „jeszcze 3 mecze z rzędu” oraz kurs minimalny, bo serie są przepłacane. Backtest w sekcji *MEGA SERIE* porównuje serie 5–7, 8–11 i 12+ meczów (z pokryciem i na fali) z prognozą modelu.
- **Wyścigi o trofea, top 5:** punkty, gole, asysty, obrońcy, centrzy, skrzydłowi, debiutanci, a dla bramkarzy zwycięstwa, shutouty i skuteczność obron. Przy grających dziś jest szansa z modelu i przycisk do kuponu.
- **Lista wszech czasów:** kto jest o krok od wyprzedzenia kolejnego zawodnika w historii NHL (top 250 w punktach, golach i asystach), z szansą, że zrobi to dziś.
- **Młodzi bramkarze, bonusy „A”:** kandydaci do 25 lat, czyli prawdopodobne kontrakty debiutanckie (API ich nie podaje, więc trzeba sprawdzić na PuckPedii). Przy każdym: postęp i prognoza na 20 zwycięstw, 1800 minut, shutouty, skuteczność obron i GAA względem mediany.

Rekordy są wpisane na stałe w `stars.py` (stan na koniec sezonu 2025/26). Jeśli ktoś pobije rekord, trzeba go tam zaktualizować.

## Totale 📈 (osobna zakładka, z kalibracją)

Dla każdego meczu liczymy średnią prognozę i szanse ponad/poniżej na typowe linie (`totals.py`):
- **gole w meczu** (5,5 i 6,5),
- **gole w 1. tercji** (1,5),
- **gole każdej drużyny** (2,5 i 3,5),
- **strzały celne każdej drużyny** (linia najbliższa średniej i ±2),
- **obrony bramkarza** każdej drużyny, z nazwiskiem przewidywanego bramkarza.

**Jak liczymy.** Bierzemy sumę surowych prognoz 18 zawodników drużyny z najdłuższym przewidywanym czasem gry. Są w niej już bramkarz i obrona rywala, przewagi, poprawka hali na strzały itd. Obrony bramkarza to strzały rywala minus gole rywala. Rozkład jest ujemny dwumianowy.

**Kalibracja.** Backtest dopasowuje dla każdego rynku średnią = a · m · (x / x̄)^b i rozrzut r na 4 sezonach. Zapisuje to w `calibration.json` w sekcji `totals`. W wynikach backtestu sekcja *TOTALE* pokazuje test na najnowszych 25% okresu: Brier skill względem stałej średniej ligi dla każdej linii oraz kalibrację w koszykach. **Dopóki backtest nie zostanie uruchomiony, zakładka działa w trybie wstępnym:** skala jest dopasowana do średnich ligi, więc liczby traktuj orientacyjnie.

**W zakładce** przy każdej linii widać szansę ponad i poniżej z kursem fair i przyciskami do kuponu. Jest też **kalkulator „Własna linia”**: wybierasz rynek, wpisujesz linię bukmachera i kursy, a strona liczy szansę i EV. Typy z totali **rozliczają się automatycznie** na zielono i czerwono z wyników meczów (gole, strzały, 1. tercja). Gole liczymy razem z dogrywką i karnymi, jak u większości bukmacherów.

## Kupon (maks. 5 typów) i rozliczanie

Na karcie zawodnika, w Typach dnia i w oknie zawodnika jest przycisk **＋ do kuponu**. Kupon (przycisk 🎫 u góry) mieści 5 typów na dany raport i zapamiętuje się w twojej przeglądarce przez 7 dni. Przy każdym typie możesz wpisać kurs, a strona policzy EV.

Rozliczanie jest automatyczne. Przy każdym przebiegu model pobiera wyniki meczów z 2 ostatnich dni (`docs/results/`). Typ jest wtedy **zielony** (trafiony), **czerwony** (nietrafiony), szary „zwrot” (zawodnik nie zagrał) albo „czeka” (mecz się jeszcze nie skończył). Wyniki nocnych meczów pojawiają się po porannym przebiegu (11:00).

## Agent AI – ocena typu (Claude)

Po raporcie automat wysyła do modelu Claude (Anthropic) kandydatów z **Typów dnia** oraz zawodników z zakładki **Okazje**. Kandydaci z Typów dnia to pary zawodnik–rynek powyżej progu, do 80 par. Z Okazji idzie do 25 zawodników: z urodzinami, rewanżem, w rodzinnych stronach albo przed jubileuszem. Wysyłamy wyłącznie liczby z naszego modelu, bez żadnych danych o tobie. Agent ocenia każdy typ w najwyżej 5 zdaniach, jak zdyscyplinowany sharp bettor, i daje werdykt „GRAJ od kursu X” albo „PAS”.

Oceny widać **tylko w Typach dnia i w zakładce Okazje**, w ramce **„🤖 Informacja od agenta AI”** z godziną oceny. Nie ma ich na kartach zawodników, w oknie zawodnika ani w kuponie. To podpowiedź AI, która może się mylić.

Uruchomienie (raz):
1. Załóż konto na **console.anthropic.com**, dodaj środki (Billing) i ustaw **limit wydatków** (Limits), np. 10 $ miesięcznie.
2. W Console otwórz **API Keys → Create Key** i skopiuj klucz (`sk-ant-…`). Pokazuje się tylko raz.
3. W repozytorium na GitHubie wejdź w **Settings → Secrets and variables → Actions → New repository secret**. Nazwa: `ANTHROPIC_API_KEY`, wartość: klucz. Klucza nie wklejaj nigdzie indziej, ani do plików, ani do commitów.
4. Uruchom **Actions → Raport NHL → Run workflow**.

Koszt: jeden przebieg z modelem `claude-sonnet-5-5` to około 20–30 centów (kandydaci idą w paczkach po 25). Gdy kandydaci nie zmienili się od poprzedniego przebiegu, agent nie wywołuje API wcale. Wychodzi zwykle 10–15 $ miesięcznie. Taniej będzie z modelem Haiku, ale oceny będą prostsze. Model zmienisz zmienną `AGENT_MODEL` w kroku „Agent AI” w `raport.yml`. Bez klucza wszystko działa jak dotąd, tylko bez ocen AI. Błąd agenta nigdy nie blokuje raportu.

## Bezpieczeństwo (przegląd wg OWASP Top 10)

| Ryzyko OWASP | Co zrobiono |
|---|---|
| A01 Kontrola dostępu | Automaty na GitHubie mają domyślnie zero uprawnień. Tylko zadanie, które zapisuje raport albo kalibrację, dostaje prawo zapisu treści repozytorium. |
| A03 Wstrzyknięcia | Dane z API NHL są sprawdzane (skróty drużyn, numery, adresy zdjęć tylko z assets.nhle.com), a każdy tekst wstawiany na stronę jest zabezpieczany. Daty wpisane w formularzu „Run workflow” trafiają do komend wyłącznie jako zmienne i tylko w formacie RRRR-MM-DD. Eksport CSV neutralizuje formuły Excela (komórki zaczynające się od = + − @). |
| A05 Konfiguracja | Każda strona ma politykę bezpieczeństwa treści (CSP): wykonuje się tylko jej własny skrypt, rozpoznawany po odcisku SHA-256, zdjęcia ładują się tylko z serwerów NHL, a nic nie jest wysyłane na zewnątrz. Do serwerów NHL nie jest wysyłany adres strony (no-referrer). |
| A06 / A08 Zależności i łańcuch dostaw | Akcje GitHuba są przypięte do konkretnych commitów, a biblioteki Pythona do konkretnych wersji. Dependabot co tydzień proponuje aktualizacje (`.github/dependabot.yml`). Czcionki są w repozytorium (folder `fonts`, licencja OFL), zamiast ładować się z Google Fonts, więc strona nie przekazuje adresów IP odwiedzających do Google (RODO). |
| A02, A04, A07, A09, A10 | Nie dotyczą: strona jest statyczna, bez logowania, haseł, formularzy i serwera. Model łączy się tylko z oficjalnym API NHL przez HTTPS. |

Kursy wpisane w Typach dnia i wybór bramkarzy są zapisywane wyłącznie w twojej przeglądarce i nigdzie nie są wysyłane.

## Kalibracja

Backtest nie tylko sprawdza model, ale też go **kalibruje**: dopasowuje poprawkę dla goli, asyst, punktów i strzałów, tak żeby prognoza 30% sprawdzała się w około 30% przypadków. Dla strzałów dobiera też rozrzut (rozkład ujemny dwumianowy zamiast Poissona). Wynik zapisuje do pliku **calibration.json** w repozytorium, a raport dzienny korzysta z niego automatycznie. W nagłówku strony widać wtedy „skalibrowany (backtest … n=…)”.

Uczciwość testu: backtest najpierw uczy kalibrację na starszych 75% okresu, a sprawdza ją na najnowszych 25%, których nie widziała. Wyniki „PRZED” i „PO kalibracji” na tych danych są w Summary. Ostateczna kalibracja zapisana do pliku jest uczona na całym okresie.

Backtest warto puszczać ponownie raz na kilka miesięcy (np. po zakończeniu sezonu), żeby kalibracja uwzględniała nowe dane.

## Sprawdź, czy model trafia (backtest)

**Najprościej na GitHubie:** wejdź w **Actions**, wybierz **Backtest NHL** i kliknij **Run workflow**. Wpisz zakres dat, np. 2025-11-01 → 2026-04-15. Pierwszy przebieg na pełnym sezonie trwa 1–3 godziny, bo pobiera historię kilkuset zawodników z 6 sezonów. Wyniki pojawią się na stronie przebiegu (w Summary), a pliki do pobrania w sekcji „Artifacts”.

W tabeli „SERIE I PECH” najważniejsza jest kolumna **Wskaźnik**, czyli stosunek wyniku faktycznego do prognozy modelu:
- jeśli 1,00 mieści się w przedziale „±”, seria nic nie dodaje do tego, co model już wie,
- jeśli wskaźnik jest wyraźnie powyżej 1 przy dużym N (np. 1,15 ± 0,08), warto dodać do modelu korektę za serię.

**Lokalnie:**

```
python nhl_model.py --backtest 2025-11-01 2026-03-31
```

Backtest przelicza model dla każdego dnia z zakresu, używając wyłącznie danych sprzed tego dnia, i porównuje prognozy z rzeczywistymi wynikami. Wyświetla dwie rzeczy:

- **Brier i „Poprawa”**: o ile model jest lepszy niż zgadywanie średniej. Wartość powyżej 0% oznacza, że model wnosi wartość.
- **Kalibrację**: czy prognozy „30%” rzeczywiście sprawdzają się w około 30% przypadków.

Zrób to przed postawieniem prawdziwych pieniędzy na podstawie modelu. Zastrzeżenie: liczba strzałów dopuszczanych przez rywala pochodzi z całego sezonu, więc w backteście ta jedna składowa zna trochę „przyszłości”.

## Ograniczenia

- **Składy i kontuzje.** Model nie zna składu na konkretny mecz. Zawodnicy, którzy opuścili 2 lub więcej ostatnich meczów drużyny, są oznaczani i domyślnie ukrywani. Mimo to sprawdź oficjalne składy i linie przed meczem.
- **Bramkarz rywala.** Model nie wie, kto stanie w bramce. Gdy gra rezerwowy, szanse strzeleckie zwykle rosną.
- **Linie i przewagi.** Awans do 1. linii albo 1. formacji przewagi szybko zmienia szanse, a model wychwytuje to dopiero po kilku meczach (przez czas na lodzie).
- **Sezon zasadniczy.** Liczony jest tylko sezon zasadniczy; mecze play-off nie trafiają do historii.
- **Szacunki, nie pewniki.** Nawet najlepszy zawodnik strzela gola w mniej niż połowie meczów.


## Potwierdzone składy i powroty (lineup.py)
- Ok. godzinę przed meczem NHL publikuje skład meczowy (gamecenter → play-by-play → rosterSpots). Dodatkowe przebiegi o 23:30 i 01:30 UTC (00:30 i 02:30 w Polsce) go pobierają:
  zawodnik w składzie po przerwie → wraca do list i Typów dnia (✅ wraca – w składzie), aktywny zawodnik spoza składu → odpada (⛔). Przy meczu pojawia się „✅ skład”.
- Bezpiecznik: skład uznajemy tylko, gdy drużyna ma 16–20 zawodników z pola i 1–3 bramkarzy (inaczej to jeszcze pełna kadra).
- Przebiegi nocne (przed 9:00 w Polsce) liczą mecze z poprzedniej daty – tej, którą mecze mają na stronie.
- Typy dnia → „🔄 Powroty i absencje – zmiany ról”: kto wraca, kogo brakuje, kto zyskał minuty/PP1 albo może je stracić.
- Backtest → „POWROTY – PIERWSZY MECZ PO PRZERWIE”: faktycznie / prognoza dla przerw 2–4, 5–9 i 10+ meczów.

## Odporność na awarie API
- Gdy serwer NHL odmawia albo nie odpowiada, `Http.get` bierze starszą kopię z cache (komunikat „używam kopii z cache” w logu) zamiast wyłączać całą sekcję.
- `docs/stars_last.json` – ostatnia udana wersja zakładki Gwiazdy; jeśli API statystyk zawiedzie, zakładka pokazuje te dane z ostrzeżeniem i datą.

## Polowanie na hat-tricka (Okazje)
- Sekcja „🎩 Polowanie na hat-tricka”: szansa na 3+ i 2+ gole z modelu (Poisson z kalibrowanej λ goli) z kursem fair, hat-tricki w ostatnich 5 sezonach (sezon zasadniczy, z podziałem na sezony i datą ostatniego), mecze z 2 golami oraz gole w ostatnich 5 meczach.
- Pokazywani: szansa na 3+ ≥ 4%, albo 2+ hat-tricki w 5 sezonach, albo hat-trick w 2+ sezonach, albo mecz z 2+ golami w ostatnich 5.
- Sezon po sezonie (liczba hat-tricków i meczów), w ilu z 5 sezonów, ile sezonów z rzędu (sezon bez gry nie przerywa), czy już w tym sezonie, ile meczów i dni od ostatniego, średni odstęp (mecze / hat-tricki) i odstępy między kolejnymi hat-trickami.
- Backtest HAT-TRICKI dodatkowo: hat-trick już w tym sezonie / jeszcze bez, 3+ sezony z rzędu, „niedawno / w normie / zaległy” względem średniego odstępu.
- Backtest → „HAT-TRICKI – 3+ GOLE VS MODEL”: czy Poisson nie zaniża 3+ goli – ogólnie, wg szansy, wg liczby hat-tricków w 5 sezonach i wg świeżych meczów z 2+ golami.

## Kary (zakładka 🥊 Kary, penalties.py)
- Dane: zapis przebiegu każdego zakończonego meczu bieżącego i poprzedniego sezonu (kary 2/4/5/10 min, bójki, kto z kim, hity, składy). Streszczenia w pamięci podręcznej (`cache/pen_games.json`, wersja 2) – raz streszczony mecz nie jest pobierany ponownie; stary `docs/pen_games.json` jest jednorazowo przenoszony i usuwany (repo nie puchnie). Tabela z dnia przed każdym meczem: `cache/pen_standings.json`.
- Prognoza meczu: kary drużyny = średnia ligi × ile kar bierze drużyna × ile kar wymusza rywal × historia pary (ściągane do średniej). Tak samo minuty kar i przewagi (kary rywala niezniesione karą równoczesną).
- Bójka w meczu: Poisson, μ = średnia ligi × bójki w meczach gospodarza × bójki w meczach gościa × historia pary; kalibracja μ = a·μᵇ.
- Kalibracja przy każdym przebiegu: każdy mecz z 2 sezonów prognozowany tylko z wcześniejszych → skala i rozrzut (ujemny dwumianowy; minuty kar w jednostkach po 2 min) oraz tabela „Co naprawdę podnosi kary” (rywal z dywizji, bójka/major w ostatnim meczu pary, wysoka porażka, B2B).
- Na stronie: linie ponad/poniżej z kursem fair, szansa na bójkę, okoliczności, zawodnicy do bójek w składzie (z bójkami przeciw dzisiejszemu rywalowi), ostatnie mecze pary i tabela drużyn.

## Serie H2H z dzisiejszym rywalem
- Seria H2H = kolejne mecze przeciw dzisiejszemu rywalowi (od najnowszego) z golem, z asystą i z punktem (gol lub asysta); sezon zasadniczy od 2021/22.
- Widać ją: na kartach zawodnika (dla rynku z aktywnej zakładki), w szybkim H2H (wszystkie trzy), jako kolumnę i sortowanie „Seria H2H”, w Typach dnia („🔁 Serie H2H z dzisiejszym rywalem”: gol 3+, asysta 4+, punkt 5+) i jako argument „za” w Na warsztat (gol 3+, asysta/punkt 5+).
- Backtest → „SERIE H2H”: czy seria z rywalem daje coś ponad model (który już liczy ×H2H).
- Kary 2 / 5 / 10 min w meczu: 2 min = kary − majory (jak kary: bierze × wymusza rywal); 5 i 10 min przychodzą seriami (bójka = 2 majory), więc model liczy szansę, że w meczu w ogóle będą (P = 1 − e^(−a·μ^b), skala dociągnięta do częstości), a 2+ / 3+ z historii „jeśli już są, to ile”. Trafność w przedziałach na dole zakładki.
- Okoliczności (13): rywal z dywizji, zacięta walka w dywizji, obie w walce o playoff, któraś bez szans, końcówka sezonu, rewanż ≤ 14 dni, w składach zawodnicy, którzy bili się ze sobą, 4+ zawodników z bójkami, fizyczne drużyny (hity), bójka / major w ostatnim meczu pary, wysoka porażka, B2B.
  Każda mierzona na historii (wynik / prognoza bez niej); do prognozy wchodzi tylko, gdy efekt > 2,5 błędu i 80+ meczów, ze ściągnięciem do 1; nakładające się dopasowywane po kolei (2 przejścia). Mnożniki: minuty kar, kary (2 min, wszystkie, drużyn, przewagi), bójka (i kary 5 min).

## Wiek i doświadczenie drużyn (Tabela, teamage.py)
- Obecne składy (roster/current) ważone minutami gry w tym sezonie (skater/summary): wiek, wiek top 6, udział minut U25 i 30+, średnie mecze playoff w karierze od 2005/06 (skater/summary gameTypeId=3, zsumowane), udział minut zawodników bez playoff, wiek bramkarza nr 1.
- „🐺 Głodne wilki”: 10 najmłodszych drużyn z szansą na playoff 10–90%; „🧓 Wyjadacze”: 10 najstarszych w tej samej sytuacji.
- Historia 10 zakończonych sezonów (rostery i TOI sezonu, wymieniani zawodnicy dzieleni równo): wiek względem średniej sezonu vs różnica % punktów 2. − 1. połowa sezonu (ćwiartki, korelacja) oraz awans do playoff drużyn „na kresce” (47–57% pkt w połowie sezonu) – młodsza vs starsza połowa. Pierwszy przebieg pobiera ok. 700 rzeczy jednorazowo (potem z pamięci podręcznej).

## Lista wszech czasów – tylko kamienie milowe (Gwiazdy)
- Pokazywane wyłącznie: wejście do top 10 (zawodnik z miejsca 11+ vs 10. miejsce) i awans na miejsca 5 → 1 (zawodnik z miejsc 2–6 vs miejsce wyżej); przesuwanie się na miejscach 7–10 i poza dziesiątką pomijamy.
- Tylko gdy realne w tym lub przyszłym sezonie (prognoza do końca sezonu + pełny sezon w obecnym tempie); przy każdym: ile brakuje, ile meczów w obecnym tempie, „w tym sezonie / raczej w przyszłym” i szansa, że stanie się to dziś.

## Prowadzenie 3:0 – i co dalej? (Tabela, blown.py)
- Źródło: score/{data} (gole z wynikiem po każdym golu), bieżący + 5 poprzednich sezonów; minione dni z pamięci podręcznej.
- 3:0 = prowadzący strzelił 3 gole, rywal żadnego. Wynik: wygrana w 60 min / wygrana po dogrywce lub karnych / porażka po dogrywce lub karnych / porażka w 60 min; podział wg tercji, w której padło 3:0, gospodarz / gość, ten sezon, playoff.
- Drużyny, które najczęściej nie dowożą 3:0 i najczęściej odrabiają 0:3, oraz lista wszystkich takich meczów (kiedy 3:0, kiedy rywal wyrównał, wynik).

## Serie drużyn (panel „📈 Serie drużyn” na stronie głównej, streaks.py)
- Teraz: ile wygranych / porażek z rzędu (porażki także po dogrywce / karnych, z liczbą takich), od kiedy, ostatnie 5 meczów; dopiski „najdłuższa w sezonie”, „N do rekordu klubu”, „rekord klubu!”, „N do rekordu NHL”.
- Najdłuższe serie W / P w tym sezonie i 3 poprzednich oraz rekord klubu (z sezonów, które API ma pod obecnym skrótem; klub przeniesiony – od przenosin), rekord NHL 17 / 17.
- Źródło: club-schedule-season; historia streszczana raz do `cache/streaks.json` (pierwszy przebieg pobiera ~1500 sezonów, potem tylko bieżący).
