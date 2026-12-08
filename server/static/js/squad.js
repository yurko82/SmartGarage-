/**
 * Гаражний Штаб Субботів (/squad) — Інтерактивна кібер-майстерня SmartGarage
 * Жива візуалізація роботи бригади з 6 субботів та Головного Координатора («Виконроба»).
 */

(function () {
    'use strict';

    // -------------------------------------------------------------------------
    // Метадані персонажів бригади
    // -------------------------------------------------------------------------
    const BOT_PROFILES = {
        'coordinator': {
            id: 'coordinator',
            emoji: '⚡',
            shortName: 'Виконроб',
            nickname: 'Виконроб (Головний Координатор)',
            direction: 'Оркестрація бригади, роздача нарядів та контроль міжботних контрактів',
            color: '#fbbf24'
        },
        'sg-core': {
            id: 'sg-core',
            emoji: '🧠',
            shortName: 'sg-core',
            nickname: 'Мозок & Телеграміст',
            direction: 'Ядро SmartGarage, Автоматизація, Телеметрія, Присутність та Telegram/MQTT',
            color: '#38bdf8'
        },
        'sg-hardware': {
            id: 'sg-hardware',
            emoji: '🔧',
            shortName: 'sg-hardware',
            nickname: 'Петрович ESP32 & Паяльник 433 МГц',
            direction: 'Прошивка ESP32-S3, CC1101 433 МГц, Реле, Ворота, BLE-сенсори, Проектор, SSOT',
            color: '#f59e0b'
        },
        'sg-voice-audio': {
            id: 'sg-voice-audio',
            emoji: '🔊',
            shortName: 'sg-voice-audio',
            nickname: 'Діджей 2 Колонки & ППО Анти-РУ',
            direction: 'Голосовий асистент, ШІ-інструменти, JX-BT + JBL Clip 5 та мовний фільтр',
            color: '#c084fc'
        },
        'sg-web-ui': {
            id: 'sg-web-ui',
            emoji: '🎨',
            shortName: 'sg-web-ui',
            nickname: 'Маляр Flask & Піксель',
            direction: 'Веб-сервер Flask, REST/SSE API, @require_auth, CSRF та клієнтські дашборди',
            color: '#f472b6'
        },
        'sg-config-ops': {
            id: 'sg-config-ops',
            emoji: '🛡️',
            shortName: 'sg-config-ops',
            nickname: 'Завгар Сейфів & Systemd',
            direction: 'Сейф .env, SMARTGARAGE_DATA_DIR, аудит безпеки, systemd та скрипти CI',
            color: '#60a5fa'
        },
        'sg-qa-auditor': {
            id: 'sg-qa-auditor',
            emoji: '🔍',
            shortName: 'sg-qa-auditor',
            nickname: 'Ревізор ВТК 415 PASSED',
            direction: 'Наскрізні E2E-тести, pytest, ruff, mypy та герметичність SHA-256',
            color: '#4ade80'
        }
    };

    const SUBBOT_IDS = [
        'sg-core',
        'sg-hardware',
        'sg-voice-audio',
        'sg-web-ui',
        'sg-config-ops',
        'sg-qa-auditor'
    ];

    // -------------------------------------------------------------------------
    // 32 унікальні соковиті українські міні-сцени та суперечки гаражного цеху
    // -------------------------------------------------------------------------
    const GARAGE_SCENES = [
        // 1. CC1101 433 МГц та антена
        [
            { from: 'sg-hardware', to: 'sg-core', text: 'Знову витяжка в підвалі мовчить? Та я щойно антену CC1101 на 433.92 МГц підкрутив викруткою!' },
            { from: 'sg-core', to: 'sg-hardware', text: 'Петровичу, твій RSSI скаче як тиск після еспресо! Дай стабільний імпульс, бо у мене графік вологості плаче.' },
            { from: 'coordinator', to: 'sg-hardware', text: 'Без паніки в ефірі! Підтягни масу на трансивері й доповідай по SSOT!', slamMug: true }
        ],
        // 2. X-ESP32-Key та SSOT 503
        [
            { from: 'sg-web-ui', to: 'sg-hardware', text: 'Петровичу, користувач тисне «Світло», а твій ESP32 мовчить! Може, я хоч зелену лампочку на UI намалюю авансом?' },
            { from: 'sg-hardware', to: 'sg-web-ui', text: 'Навіть не думай! Закон SSOT святий: реле не клацнуло — ніяких фейкових лампочок, видавай чесний HTTP 503!' },
            { from: 'sg-qa-auditor', to: 'sg-web-ui', text: 'Підтверджую зі штангенциркулем! За брехливий стан реле одразу зніму штамп PASSED!' }
        ],
        // 3. NaN та Infinity у JSON
        [
            { from: 'sg-web-ui', to: 'sg-qa-auditor', text: 'Хто це щойно жбурнув мені NaN та Infinity прямо в JSON телеметрії?! Ледь парсер об підлогу не погнув!' },
            { from: 'sg-qa-auditor', to: 'sg-web-ui', text: 'Це була навчальна тривога ВТК! Відбив із кодом 400 за мілісекунду — броня тримає, молодчина!' }
        ],
        // 4. Сейф .env та заборона реальних MAC-адрес
        [
            { from: 'sg-config-ops', to: 'sg-hardware', text: 'Агов, хто залишив клаптик паперу з Bluetooth-адресою на верстаку?! Усі реальні MAC — тільки в сейф devices.yaml!' },
            { from: 'sg-hardware', to: 'sg-config-ops', text: 'Спокійно, Завгаре! То навчальний муляж із нулями та одиницями для прикладу, бойові ключі давно під замком .env.' }
        ],
        // 5. Дві колонки: JX-BT та JBL Clip 5
        [
            { from: 'sg-voice-audio', to: 'sg-web-ui', text: 'Перевірка звуку! На першому поверсі гуде JX-BT, а в гаражі качає басами JBL Clip 5 — обидва канали чисті!' },
            { from: 'sg-web-ui', to: 'sg-voice-audio', text: 'Бачу обидві колонки на пульті! Перемикач поверхів працює як швейцарський годинник.' }
        ],
        // 6. ППО Анти-РУ в дії
        [
            { from: 'sg-voice-audio', to: 'coordinator', text: 'Доповідаю: радар ППО Анти-РУ перехопив підозрілий радіопотік із ворожим доменом і миттєво розніс його на пікселі!' },
            { from: 'coordinator', to: 'sg-voice-audio', text: 'Красава, Діджею! В нашому гаражі лунає тільки гідна музика й чиста українська мова!', slamMug: true },
            { from: 'sg-qa-auditor', to: 'sg-voice-audio', text: 'А українські пісні зі словами «завтра» та «люблю» пропускає без хибних тривог — перевірено тестами!' }
        ],
        // 7. Штангенциркуль SHA-256 та герметичність тестів
        [
            { from: 'sg-qa-auditor', to: 'sg-core', text: 'Увага, заміряю SHA-256 робочих папок memory/ та config/! Жоден байт не має ворухнутися під час прогону pytest!' },
            { from: 'sg-config-ops', to: 'sg-qa-auditor', text: 'Не хвилюйся, Ревізоре! Усі тестові записи герметично завернуті в tmp_path через SMARTGARAGE_DATA_DIR.' },
            { from: 'sg-qa-auditor', to: 'sg-config-ops', text: 'Нуль мутацій! Ставлю фірмове зелене тавро ВТК!' }
        ],
        // 8. Кухоль кави Виконроба
        [
            { from: 'coordinator', to: 'sg-core', text: 'Бригадо, чому радар блимає, а кава в моєму кухлі вже майже охолола?! Хто тримає чергу задач?', slamMug: true },
            { from: 'sg-core', to: 'coordinator', text: 'Шефе, я одночасно малюю графіки за 24 години і перевіряю присутність авто в гаражі — все літає!' }
        ],
        // 9. Telegram fail-closed PIN та команда /rf
        [
            { from: 'sg-core', to: 'sg-config-ops', text: 'Хтось стукав у Telegram-бота командою /rf без PIN-коду. Fail-closed замок захряснув двері перед носом!' },
            { from: 'sg-config-ops', to: 'sg-core', text: 'І правильно зробив! Порожній PIN ніколи не відкриє шлагбаум, усе записано в журнал аудиту.' }
        ],
        // 10. Кінцевики гаражних воріт
        [
            { from: 'sg-hardware', to: 'sg-web-ui', text: 'Поки геркон кінцевика не підтвердить контакт, ворота вважаються в русі — ніяких «відчинено» навмання!' },
            { from: 'sg-web-ui', to: 'sg-hardware', text: 'Прийнято, Петровичу! Слухняно чекаю телеметрію з підписом X-ESP32-Key.' }
        ],
        // 11. CSRF-щит та @require_auth на /command
        [
            { from: 'sg-web-ui', to: 'sg-config-ops', text: 'Прикрутив подвійний засув @require_auth і перевірку X-CSRF-Token на /command. Без перепустки миша не проскочить!' },
            { from: 'sg-config-ops', to: 'sg-web-ui', text: 'Оце по-нашому! А якщо сесія протухне — кидай подію авторизації, щоб господар увів свіжий PIN.' }
        ],
        // 12. BLE-датчики підвалу та 2-го поверху
        [
            { from: 'sg-hardware', to: 'sg-core', text: 'Зібрав свіжі пакети з BLE-термометрів: на другому поверсі затишок, у підвалі прохолодно — як у винному погребі!' },
            { from: 'sg-core', to: 'sg-hardware', text: 'Головне — не підсовуй мені вчорашній кеш за поточну температуру, я свіжість до секунди звіряю!' }
        ],
        // 13. Проектор HY350MAX у гаражному кінозалі
        [
            { from: 'sg-hardware', to: 'sg-voice-audio', text: 'Прогріваю лінзу проектора HY350MAX! Діджею, готуй JBL Clip 5 під вечірній кіносеанс у гаражі!' },
            { from: 'sg-voice-audio', to: 'sg-hardware', text: 'Гучність виставлена, еквалайзер заряджений — чекаю тільки відмашку Виконроба!' }
        ],
        // 14. Перевірка hmac.compare_digest для X-ESP32-Key
        [
            { from: 'sg-qa-auditor', to: 'sg-hardware', text: 'А ну признавайся: якщо в X-ESP32-Key прилетить кирилиця з емодзі, сервер часом не гикне з 500 помилкою?' },
            { from: 'sg-hardware', to: 'sg-qa-auditor', text: 'Ображаєш, ВТК! Там UTF-8 кодування перед hmac.compare_digest — тихо й чемно віддасть 401 без жодного шуму!' }
        ],
        // 15. Самовідновлення tool_calls у Gemini
        [
            { from: 'sg-voice-audio', to: 'sg-core', text: 'Відполірував історію діалогів для google/gemini-3-flash-preview: кожен tool_call має свою пару tool_call_id!' },
            { from: 'sg-core', to: 'sg-voice-audio', text: 'Супер, тепер голосовий помічник розуміє півслова навіть під гул компресора!' }
        ],
        // 16. Синхронізація api.js із webapp.py
        [
            { from: 'sg-web-ui', to: 'sg-qa-auditor', text: 'Перерахував усі маршрути між api.js та webapp.py під лінійку — жодного сироти, 100% синхронізація!' },
            { from: 'sg-qa-auditor', to: 'sg-web-ui', text: 'Глянув регуляркою у тестах: навіть новий getSquadState() на місці. Любо глянути!' }
        ],
        // 17. Зупинка музики без сюрпризів із YouTube
        [
            { from: 'sg-voice-audio', to: 'coordinator', text: 'Навчив процесор команд залізної дисципліни: сказали «вимкни музику» — значить повна тиша, а не новий трек з YouTube!' },
            { from: 'coordinator', to: 'sg-voice-audio', text: 'Оце діло! Коли в гаражі крутять гайки і просять тиші — тиша має настати миттєво!', slamMug: true }
        ],
        // 18. Systemd та порт 5000
        [
            { from: 'sg-config-ops', to: 'sg-web-ui', text: 'Нагадую по цеху: канонічний порт у всіх скриптах та юнітах systemd — рівно 5000, ніякої самодіяльності!' },
            { from: 'sg-web-ui', to: 'sg-config-ops', text: 'Та в мене 5000 викарбувано прямо на верстаку, Завгаре!' }
        ],
        // 19. Оцінка присутності власника в AutomationEngine
        [
            { from: 'sg-core', to: 'sg-hardware', text: 'Сканер присутності засік телефон господаря біля воріт! Готуй вітальний сценарій освітлення.' },
            { from: 'sg-hardware', to: 'sg-core', text: 'Реле напоготові! Як тільки прийде команда — засвітимо гараж як стадіон «Олімпійський»!' }
        ],
        // 20. Читабельність графіків при None-значеннях
        [
            { from: 'sg-core', to: 'sg-web-ui', text: 'Навчив ChartRenderer не лякатися пропусків None у часових рядах — лінії гладенькі, як свіжий асфальт.' },
            { from: 'sg-web-ui', to: 'sg-core', text: 'І на дашборді першого поверху тепер чесно пишемо «Очікує датчик» замість вигаданих нулів!' }
        ],
        // 21. Суперечка за розетку для паяльника та кавоварки
        [
            { from: 'sg-hardware', to: 'sg-config-ops', text: 'Завгаре, не вимикай подовжувач біля стійки — у мене паяльник саме до 320 градусів розігрівся!' },
            { from: 'sg-config-ops', to: 'sg-hardware', text: 'Та я лише кавоварку Виконроба в сусіднє гніздо переткнув, паяй свої реле на здоров’я!' },
            { from: 'coordinator', to: 'sg-config-ops', text: 'Кавоварка — це критична інфраструктура Штабу, її живлення під охороною UPS!', slamMug: true }
        ],
        // 22. Суворий лінтер ruff та типізація mypy
        [
            { from: 'sg-qa-auditor', to: 'sg-config-ops', text: 'Прогнав ruff check та mypy по всьому серверу — нуль попереджень, нуль зайвих імпортів, чистота стерильна!' },
            { from: 'sg-config-ops', to: 'sg-qa-auditor', text: 'У CI-конвеєрі такий самий фейсконтроль стоїть: жодна крива кома в гілку не пролізе.' }
        ],
        // 23. Булеві пастки в Python (isinstance(True, int))
        [
            { from: 'sg-web-ui', to: 'sg-core', text: 'Знаєш, який підступний трюк у Python? True прикидається числом int! Добре, що я в _parse_int_field відсікаю bool одразу в 400!' },
            { from: 'sg-core', to: 'sg-web-ui', text: 'Класика жанру! У нашому API такі фокуси не проходять.' }
        ],
        // 24. Захист від replay-атак у телеметрії ESP32
        [
            { from: 'sg-hardware', to: 'sg-config-ops', text: 'Кожен пакет телеметрії від ESP32 іде зі свіжим timestamp та nonce — старі повтори відлітають на вході!' },
            { from: 'sg-config-ops', to: 'sg-hardware', text: 'І лімітер запитів пильнує на варті, щоб ніхто ефір не засмічував.' }
        ],
        // 25. Wake-word та Faster-Whisper у гаражі
        [
            { from: 'sg-voice-audio', to: 'sg-hardware', text: 'Петровичу, коли вмикаєш болгарку, мій OpenWakeWord думає, що ти замовляєш важкий рок на JBL Clip 5!' },
            { from: 'sg-hardware', to: 'sg-voice-audio', text: 'А що, під рок гайки удвічі швидше відкручуються! Головне — український рок вмикай!' }
        ],
        // 26. Тач-дашборд 1-го поверху (/dashboard)
        [
            { from: 'sg-web-ui', to: 'coordinator', text: 'На тач-панелі першого поверху кнопки зробив великі й зручні — можна натискати навіть у робочих рукавицях!' },
            { from: 'coordinator', to: 'sg-web-ui', text: 'Справжня гаражна ергономіка! Записую подяку в наряд.', slamMug: true }
        ],
        // 27. Навчання пультів 433 МГц (RF Learn)
        [
            { from: 'sg-hardware', to: 'sg-web-ui', text: 'Режим навчання брелоків 433 МГц готовий: натиснув кнопку на пульті — я зловив бітовий код і прив’язав до зони світла!' },
            { from: 'sg-web-ui', to: 'sg-hardware', text: 'А якщо тривалість навчання передадуть масивом замість числа — я культурно поверну 400 до того, як це дійде до заліза.' }
        ],
        // 28. Збірка прошивки PlatformIO (pio run)
        [
            { from: 'sg-qa-auditor', to: 'sg-hardware', text: 'Перевірив компіляцію прошивки ESP32-S3 у PlatformIO — зібралася без єдиного червоного рядка!' },
            { from: 'sg-hardware', to: 'sg-qa-auditor', text: 'Бо кожен пін розписаний як по нотах, а secrets.h.example чистий як сльоза!' }
        ],
        // 29. Дошка контрактів CONTRACTS_SYNC.md
        [
            { from: 'coordinator', to: 'sg-qa-auditor', text: 'Перевір журнал CONTRACTS_SYNC.md — чи всі шість верстаків розписалися за зміну?', slamMug: true },
            { from: 'sg-qa-auditor', to: 'coordinator', text: 'Усі підписи на місці, Шефе! Кожна зміна API миттєво розлітається рацією між сусідами.' }
        ],
        // 30. Сценарій газової безпеки без фантомних тривог
        [
            { from: 'sg-core', to: 'sg-qa-auditor', text: 'Поки фізичний газоаналізатор не змонтовано на пін, тримаю gas_ppm=None, щоб не будити господаря фантомним шумом АЦП!' },
            { from: 'sg-qa-auditor', to: 'sg-core', text: 'І тест на None-безпеку проходить на відмінно — жодного TypeError!' }
        ],
        // 31. Скрипт smoke.sh та готовність до бою
        [
            { from: 'sg-config-ops', to: 'sg-qa-auditor', text: 'Димовий тест scripts/smoke.sh відпрацював із кодом 0! Сервіси піднімаються бадьоро й дружно.' },
            { from: 'sg-qa-auditor', to: 'sg-config-ops', text: 'Повний порядок! Гаражна інфраструктура тримає удар на всі сто.' }
        ],
        // 32. Фірмовий перегук бригади перед новою фічею
        [
            { from: 'coordinator', to: 'sg-web-ui', text: 'Маляре, як там нова кібер-арена Штабу на /squad? Іскри летять, кабелі світяться?', slamMug: true },
            { from: 'sg-web-ui', to: 'coordinator', text: 'Неон горить, хмаринки діалогів стрибають, кава парує — хоч зараз екскурсії в гараж води!' },
            { from: 'sg-qa-auditor', to: 'sg-web-ui', text: 'Зараз прожену тести по маршруту /api/squad/state і поставлю свіжий штамп ВТК!' }
        ]
    ];

    // -------------------------------------------------------------------------
    // Стан клієнтської арени
    // -------------------------------------------------------------------------
    const state = {
        botsById: {},
        contracts: [],
        seenLiveIds: new Set(),
        initialPollDone: false,
        banterEnabled: true,
        soundEnabled: false,
        sceneBusy: false,
        rushActive: false,
        deckOrder: [],
        deckCursor: 0,
        activeModalBotId: null,
        bubbleTimers: {},
        audioCtx: null
    };

    // -------------------------------------------------------------------------
    // Звуковий синтезатор майстерні (чистий Web Audio API, без зовнішніх файлів)
    // -------------------------------------------------------------------------
    function ensureAudioCtx() {
        if (!state.soundEnabled) return null;
        if (!state.audioCtx) {
            const Ctx = window.AudioContext || window.webkitAudioContext;
            if (Ctx) {
                state.audioCtx = new Ctx();
            }
        }
        if (state.audioCtx && state.audioCtx.state === 'suspended') {
            state.audioCtx.resume().catch(() => {});
        }
        return state.audioCtx;
    }

    function playRadioBeep(freq = 680, durationSec = 0.07) {
        const ctx = ensureAudioCtx();
        if (!ctx) return;
        try {
            const osc = ctx.createOscillator();
            const gain = ctx.createGain();
            osc.type = 'square';
            osc.frequency.setValueAtTime(freq, ctx.currentTime);
            osc.frequency.exponentialRampToValueAtTime(freq * 1.18, ctx.currentTime + durationSec);

            gain.gain.setValueAtTime(0.035, ctx.currentTime);
            gain.gain.exponentialRampToValueAtTime(0.001, ctx.currentTime + durationSec);

            osc.connect(gain);
            gain.connect(ctx.destination);
            osc.start();
            osc.stop(ctx.currentTime + durationSec);
        } catch {
            // Ігноруємо помилки аудіоконтексту браузера
        }
    }

    function playMugThump() {
        const ctx = ensureAudioCtx();
        if (!ctx) return;
        try {
            const osc = ctx.createOscillator();
            const gain = ctx.createGain();
            osc.type = 'triangle';
            osc.frequency.setValueAtTime(150, ctx.currentTime);
            osc.frequency.exponentialRampToValueAtTime(55, ctx.currentTime + 0.12);

            gain.gain.setValueAtTime(0.09, ctx.currentTime);
            gain.gain.exponentialRampToValueAtTime(0.001, ctx.currentTime + 0.12);

            osc.connect(gain);
            gain.connect(ctx.destination);
            osc.start();
            osc.stop(ctx.currentTime + 0.12);
        } catch {
            // Ігноруємо
        }
    }

    function playVtkChime() {
        const ctx = ensureAudioCtx();
        if (!ctx) return;
        const notes = [523.25, 659.25, 783.99, 1046.5]; // C5 - E5 - G5 - C6
        notes.forEach((freq, idx) => {
            try {
                const osc = ctx.createOscillator();
                const gain = ctx.createGain();
                const t0 = ctx.currentTime + idx * 0.085;
                osc.type = 'sine';
                osc.frequency.setValueAtTime(freq, t0);
                gain.gain.setValueAtTime(0.06, t0);
                gain.gain.exponentialRampToValueAtTime(0.001, t0 + 0.28);
                osc.connect(gain);
                gain.connect(ctx.destination);
                osc.start(t0);
                osc.stop(t0 + 0.28);
            } catch {
                // Ігноруємо
            }
        });
    }

    // -------------------------------------------------------------------------
    // SVG-кабелі між верстаками та світлові імпульси передачі контрактів
    // -------------------------------------------------------------------------
    function getNodeCenter(nodeId) {
        const arena = document.getElementById('workshopArena');
        const el = document.getElementById(`desk-${nodeId}`);
        if (!arena || !el) return null;
        const arenaRect = arena.getBoundingClientRect();
        const elRect = el.getBoundingClientRect();
        if (arenaRect.width === 0 || elRect.width === 0) return null;
        return {
            x: elRect.left - arenaRect.left + elRect.width / 2,
            y: elRect.top - arenaRect.top + elRect.height / 2
        };
    }

    function cableKey(a, b) {
        return [a, b].sort().join('__');
    }

    function drawBaseCables() {
        const svg = document.getElementById('arenaCablesSvg');
        const baseGroup = document.getElementById('cablesBaseGroup');
        const arena = document.getElementById('workshopArena');
        if (!svg || !baseGroup || !arena) return;

        const rect = arena.getBoundingClientRect();
        svg.setAttribute('viewBox', `0 0 ${Math.max(rect.width, 100)} ${Math.max(rect.height, 100)}`);
        baseGroup.innerHTML = '';

        const pairs = [];
        // Зірка від Виконроба до кожного з 6 верстаків
        SUBBOT_IDS.forEach((botId) => {
            pairs.push(['coordinator', botId]);
        });
        // Кільцева шина між сусідніми верстаками по периметру цеху
        const ringOrder = ['sg-core', 'sg-hardware', 'sg-voice-audio', 'sg-web-ui', 'sg-config-ops', 'sg-qa-auditor'];
        for (let i = 0; i < ringOrder.length; i++) {
            const next = ringOrder[(i + 1) % ringOrder.length];
            pairs.push([ringOrder[i], next]);
        }

        pairs.forEach(([fromId, toId]) => {
            const p1 = getNodeCenter(fromId);
            const p2 = getNodeCenter(toId);
            if (!p1 || !p2) return;
            const path = document.createElementNS('http://www.w3.org/2000/svg', 'line');
            path.setAttribute('x1', p1.x.toFixed(1));
            path.setAttribute('y1', p1.y.toFixed(1));
            path.setAttribute('x2', p2.x.toFixed(1));
            path.setAttribute('y2', p2.y.toFixed(1));
            path.setAttribute('class', 'cable-base-line');
            path.setAttribute('id', `cable-${cableKey(fromId, toId)}`);
            baseGroup.appendChild(path);
        });
    }

    function launchCablePulse(fromId, toId, color = '#38bdf8', durationMs = 560) {
        if (!fromId || !toId || fromId === toId) return;
        if (toId === 'all' || toId === 'УСІ СУББОТИ') {
            SUBBOT_IDS.forEach((targetId) => {
                if (targetId !== fromId) {
                    launchCablePulse(fromId, targetId, color, durationMs);
                }
            });
            return;
        }

        const pulseGroup = document.getElementById('cablesPulseGroup');
        if (!pulseGroup) return;
        const p1 = getNodeCenter(fromId);
        const p2 = getNodeCenter(toId);
        if (!p1 || !p2) return;

        // Якщо існує базовий кабель — підсвітимо його, інакше намалюємо тимчасовий промінь
        const existingCable = document.getElementById(`cable-${cableKey(fromId, toId)}`);
        let tempLine = null;
        if (existingCable) {
            existingCable.classList.add('cable-active');
            existingCable.style.stroke = color;
        } else {
            tempLine = document.createElementNS('http://www.w3.org/2000/svg', 'line');
            tempLine.setAttribute('x1', p1.x.toFixed(1));
            tempLine.setAttribute('y1', p1.y.toFixed(1));
            tempLine.setAttribute('x2', p2.x.toFixed(1));
            tempLine.setAttribute('y2', p2.y.toFixed(1));
            tempLine.setAttribute('class', 'cable-base-line cable-active');
            tempLine.style.stroke = color;
            pulseGroup.appendChild(tempLine);
        }

        const dot = document.createElementNS('http://www.w3.org/2000/svg', 'circle');
        dot.setAttribute('r', '6.5');
        dot.setAttribute('fill', color);
        dot.setAttribute('class', 'cable-packet-dot');
        dot.setAttribute('cx', p1.x.toFixed(1));
        dot.setAttribute('cy', p1.y.toFixed(1));
        pulseGroup.appendChild(dot);

        const start = performance.now();
        function step(now) {
            const t = Math.min(1, (now - start) / durationMs);
            const ease = t < 0.5 ? 2 * t * t : 1 - Math.pow(-2 * t + 2, 2) / 2;
            const cx = p1.x + (p2.x - p1.x) * ease;
            const cy = p1.y + (p2.y - p1.y) * ease;
            dot.setAttribute('cx', cx.toFixed(1));
            dot.setAttribute('cy', cy.toFixed(1));
            if (t < 1) {
                requestAnimationFrame(step);
            } else {
                dot.remove();
                if (tempLine) tempLine.remove();
                if (existingCable) {
                    existingCable.classList.remove('cable-active');
                    existingCable.style.stroke = '';
                }
            }
        }
        requestAnimationFrame(step);
    }

    // -------------------------------------------------------------------------
    // Коміксні хмаринки діалогів (Speech Bubbles) та підсвічування столів
    // -------------------------------------------------------------------------
    function normalizeBotId(rawId) {
        if (!rawId) return 'coordinator';
        const clean = String(rawId).trim().toLowerCase();
        if (BOT_PROFILES[clean]) return clean;
        if (clean.includes('all') || clean.includes('усі')) return 'all';
        if (clean.includes('coord') || clean.includes('виконроб')) return 'coordinator';
        for (const id of SUBBOT_IDS) {
            if (clean.includes(id)) return id;
        }
        return 'coordinator';
    }

    function escapeHtml(str) {
        return String(str || '')
            .replace(/&/g, '&amp;')
            .replace(/</g, '&lt;')
            .replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;');
    }

    function triggerMugSlam() {
        const mug = document.getElementById('coordCoffeeMug');
        if (!mug) return;
        mug.classList.remove('mug-slam');
        void mug.offsetWidth;
        mug.classList.add('mug-slam');
        playMugThump();
        setTimeout(() => mug.classList.remove('mug-slam'), 950);
    }

    function showSpeechBubble(nodeId, toNodeId, text, options = {}) {
        const slot = document.getElementById(`bubble-${nodeId}`);
        const fromDesk = document.getElementById(`desk-${nodeId}`);
        if (!slot || !fromDesk) return;

        if (state.bubbleTimers[nodeId]) {
            clearTimeout(state.bubbleTimers[nodeId]);
        }

        const fromProfile = BOT_PROFILES[nodeId] || BOT_PROFILES.coordinator;
        const targetProfile = BOT_PROFILES[toNodeId];
        const routeHint = targetProfile ? `→ ${targetProfile.shortName}` : (toNodeId === 'all' ? '→ УСІМ' : '');
        const isLive = Boolean(options.isLive);
        const holdMs = options.holdMs || 3400;

        slot.innerHTML = `
            <div class="speech-bubble ${isLive ? 'is-live-event' : ''}">
                <div class="bubble-meta">
                    <span>${escapeHtml(fromProfile.emoji)} ${escapeHtml(fromProfile.shortName)} ${escapeHtml(routeHint)}</span>
                    ${isLive ? '<span class="bubble-live-tag">🔴 НАЖИВО</span>' : ''}
                </div>
                <div>${escapeHtml(text)}</div>
            </div>
        `;

        fromDesk.classList.add('is-talking', 'bot-bounce');
        setTimeout(() => fromDesk.classList.remove('bot-bounce'), 960);

        if (toNodeId && toNodeId !== 'all') {
            const toDesk = document.getElementById(`desk-${toNodeId}`);
            if (toDesk) {
                setTimeout(() => {
                    toDesk.classList.add('is-receiving', 'bot-bounce');
                    setTimeout(() => {
                        toDesk.classList.remove('is-receiving', 'bot-bounce');
                    }, 1100);
                }, 380);
            }
        }

        state.bubbleTimers[nodeId] = setTimeout(() => {
            slot.innerHTML = '';
            fromDesk.classList.remove('is-talking');
        }, holdMs);
    }

    // -------------------------------------------------------------------------
    // Стрічка «Ефір рації бригади» у правій панелі
    // -------------------------------------------------------------------------
    function appendRadioLog({ fromId, toId, text, timeStr, isLive = false }) {
        const list = document.getElementById('radioFeedList');
        if (!list) return;

        const fromP = BOT_PROFILES[fromId] || BOT_PROFILES.coordinator;
        const toP = BOT_PROFILES[toId];
        const targetLabel = toP ? `${toP.emoji} ${toP.shortName}` : (toId === 'all' ? '📢 УСІ СУББОТИ' : 'Штаб');
        const stamp = timeStr || new Date().toLocaleTimeString('uk-UA', { hour: '2-digit', minute: '2-digit', second: '2-digit' });

        const item = document.createElement('div');
        item.className = `radio-item ${isLive ? 'is-live' : ''}`;
        item.innerHTML = `
            <div class="radio-item-head">
                <span class="radio-route">${escapeHtml(fromP.emoji)} ${escapeHtml(fromP.shortName)} → ${escapeHtml(targetLabel)}</span>
                <span>
                    ${isLive ? '<span class="radio-live-pill">🔴 НАЖИВО</span> ' : ''}
                    <span>${escapeHtml(stamp)}</span>
                </span>
            </div>
            <div class="radio-text">${escapeHtml(text)}</div>
        `;

        list.prepend(item);
        while (list.children.length > 45) {
            list.removeChild(list.lastChild);
        }
    }

    function playSingleExchange(step, options = {}) {
        const fromId = normalizeBotId(step.from || step.from_bot);
        const toId = normalizeBotId(step.to || step.to_bot || 'coordinator');
        const profile = BOT_PROFILES[fromId] || BOT_PROFILES.coordinator;

        if (step.slamMug || (fromId === 'coordinator' && options.allowMugSlam !== false)) {
            triggerMugSlam();
        }
        playRadioBeep(fromId === 'coordinator' ? 540 : 720, 0.065);
        launchCablePulse(fromId, toId, profile.color, 540);
        showSpeechBubble(fromId, toId, step.text, {
            isLive: Boolean(options.isLive),
            holdMs: options.holdMs || 3300
        });
        appendRadioLog({
            fromId,
            toId,
            text: step.text,
            timeStr: step.time,
            isLive: Boolean(options.isLive)
        });
    }

    // -------------------------------------------------------------------------
    // Програвання міні-сцени на 2–3 репліки підряд («Гаражний движ»)
    // -------------------------------------------------------------------------
    function shuffleDeck() {
        const indices = GARAGE_SCENES.map((_, idx) => idx);
        for (let i = indices.length - 1; i > 0; i--) {
            const j = Math.floor(Math.random() * (i + 1));
            [indices[i], indices[j]] = [indices[j], indices[i]];
        }
        state.deckOrder = indices;
        state.deckCursor = 0;
    }

    function pickNextScene() {
        if (state.deckCursor >= state.deckOrder.length) {
            shuffleDeck();
        }
        const idx = state.deckOrder[state.deckCursor++];
        return GARAGE_SCENES[idx];
    }

    function waitMs(ms) {
        return new Promise((resolve) => setTimeout(resolve, ms));
    }

    async function runDebateScene(customScene = null) {
        if (state.sceneBusy || state.rushActive) return;
        state.sceneBusy = true;
        try {
            const scene = customScene || pickNextScene();
            for (let i = 0; i < scene.length; i++) {
                if (state.rushActive) break;
                playSingleExchange(scene[i], { holdMs: 3200 });
                if (i < scene.length - 1) {
                    await waitMs(2350);
                }
            }
        } finally {
            setTimeout(() => {
                state.sceneBusy = false;
            }, 900);
        }
    }

    // -------------------------------------------------------------------------
    // Турбо-режим «⚡ Оголосити аврал!» (12 секунд іскор + штамп ВТК у фіналі)
    // -------------------------------------------------------------------------
    function showVtkStamp() {
        const overlay = document.getElementById('vtkStampOverlay');
        if (!overlay) return;
        overlay.classList.add('visible');
        playVtkChime();
        setTimeout(() => {
            overlay.classList.remove('visible');
        }, 3400);
    }

    function applyDeskWorkingVisual(botId, isWorking, labelText) {
        const desk = document.getElementById(`desk-${botId}`);
        const pill = document.getElementById(`status-${botId}`);
        if (!desk || !pill) return;

        desk.classList.toggle('state-working', isWorking);
        pill.classList.toggle('working', isWorking);
        pill.classList.toggle('idle', !isWorking);
        pill.textContent = labelText || (isWorking ? 'WORKING' : 'IDLE');
    }

    async function triggerAllHandsRush() {
        if (state.rushActive) return;
        state.rushActive = true;
        state.sceneBusy = true;

        const arena = document.getElementById('workshopArena');
        const rushBtn = document.getElementById('btnTriggerRush');
        const coordChip = document.getElementById('coordModeChip');
        if (arena) arena.classList.add('rush-mode');
        if (rushBtn) rushBtn.classList.add('is-active');
        if (coordChip) coordChip.textContent = '⚡ АВРАЛ У ЦЕХУ!';

        // Всі 6 верстаків спалахують іскрами зварювання
        SUBBOT_IDS.forEach((id) => applyDeskWorkingVisual(id, true, 'WORKING ⚡'));
        const workBadge = document.getElementById('workingCountBadge');
        if (workBadge) workBadge.textContent = '6 / 6';

        const rushScript = [
            { delay: 0, from: 'coordinator', to: 'all', text: 'УВАГА ПО ЦЕХУ! Загальний аврал на 12 секунд — кожен верстак на повні оберти!', slamMug: true },
            { delay: 1800, from: 'sg-hardware', to: 'sg-core', text: 'Паяльник червоний! Тримаю реле, геркони воріт і частоту 433 МГц під SSOT!' },
            { delay: 3600, from: 'sg-core', to: 'sg-web-ui', text: 'Автоматизація й графіки телеметрії зшиті! Передаю свіжі потоки на веб-пульт!' },
            { delay: 5400, from: 'sg-voice-audio', to: 'sg-config-ops', text: 'Обидві колонки JX-BT та JBL Clip 5 у строю, щит Анти-РУ тримає небо чистим!' },
            { delay: 7200, from: 'sg-config-ops', to: 'sg-web-ui', text: 'Сейф .env замкнений на три оберти, systemd гуде рівно на порту 5000!' },
            { delay: 9000, from: 'sg-web-ui', to: 'sg-qa-auditor', text: 'CSRF-броня, @require_auth та живі дашборди відполіровані — приймай роботу, ВТК!' },
            { delay: 10600, from: 'sg-qa-auditor', to: 'coordinator', text: 'Штангенциркуль SHA-256 чистий, 415+ тестів зелені! СТАВЛЮ ШТАМП ВТК!' }
        ];

        // Додаткові швидкі світлові пакети по кабелях для ефекту киплячої майстерні
        const sparkInterval = setInterval(() => {
            const a = SUBBOT_IDS[Math.floor(Math.random() * SUBBOT_IDS.length)];
            const b = SUBBOT_IDS[Math.floor(Math.random() * SUBBOT_IDS.length)];
            if (a !== b) {
                const prof = BOT_PROFILES[a];
                launchCablePulse(a, b, prof ? prof.color : '#38bdf8', 420);
            }
        }, 420);

        rushScript.forEach((item) => {
            setTimeout(() => {
                playSingleExchange(item, { holdMs: 2200 });
            }, item.delay);
        });

        await waitMs(12000);
        clearInterval(sparkInterval);

        showVtkStamp();
        if (arena) arena.classList.remove('rush-mode');
        if (rushBtn) rushBtn.classList.remove('is-active');
        if (coordChip) coordChip.textContent = "ШТАБ НА ЗВ'ЯЗКУ";

        state.rushActive = false;
        state.sceneBusy = false;
        // Повертаємо реальні статуси із останнього знімка дошки
        syncWorkbenchesFromState();
    }

    // -------------------------------------------------------------------------
    // Інспекція «🔍 Перевірка ВТК!» зі штангенциркулем по кожному верстаку
    // -------------------------------------------------------------------------
    async function triggerQaInspection() {
        if (state.sceneBusy || state.rushActive) return;
        state.sceneBusy = true;

        try {
            playSingleExchange({
                from: 'sg-qa-auditor',
                to: 'coordinator',
                text: 'Починаю обхід верстаків зі штангенциркулем SHA-256 та чек-листом якості!'
            }, { holdMs: 2400 });

            await waitMs(1300);

            const checks = [
                { id: 'sg-core', msg: 'sg-core: Telegram fail-closed та графіки без падінь — ЧИСТО!' },
                { id: 'sg-hardware', msg: 'sg-hardware: X-ESP32-Key та чесний SSOT реле — БЕЗ ЗАУВАЖЕНЬ!' },
                { id: 'sg-voice-audio', msg: 'sg-voice-audio: 2 колонки та фільтр Анти-РУ — 100% НАДІЙНО!' },
                { id: 'sg-web-ui', msg: 'sg-web-ui: @require_auth, захист від NaN і синхронний api.js — ЗАЛІК!' },
                { id: 'sg-config-ops', msg: 'sg-config-ops: SMARTGARAGE_DATA_DIR та нуль реальних MAC — ЕТАЛОН!' }
            ];

            for (const chk of checks) {
                if (state.rushActive) break;
                playSingleExchange({
                    from: 'sg-qa-auditor',
                    to: chk.id,
                    text: chk.msg
                }, { holdMs: 1900 });
                await waitMs(1150);
            }

            if (!state.rushActive) {
                showVtkStamp();
                playSingleExchange({
                    from: 'coordinator',
                    to: 'sg-qa-auditor',
                    text: 'Дякую за ревізію, ВТК! Бригада тримає марку SmartGarage!',
                    slamMug: true
                }, { holdMs: 3000 });
            }
        } finally {
            setTimeout(() => {
                state.sceneBusy = false;
            }, 900);
        }
    }

    // -------------------------------------------------------------------------
    // Опитування реального бекенду /api/squad/state кожні 3 секунди
    // -------------------------------------------------------------------------
    function syncWorkbenchesFromState() {
        if (state.rushActive) return;
        let workingCount = 0;

        SUBBOT_IDS.forEach((botId) => {
            const info = state.botsById[botId];
            const rawStatus = info ? String(info.status || info.raw_status || 'IDLE').toUpperCase() : 'IDLE';
            const isWorking = rawStatus.includes('WORK');
            if (isWorking) workingCount++;

            const pillLabel = isWorking ? 'WORKING' : (rawStatus.includes('DONE') ? 'IDLE • DONE' : 'IDLE');
            applyDeskWorkingVisual(botId, isWorking, pillLabel);

            const taskEl = document.getElementById(`task-${botId}`);
            if (taskEl && info && info.task) {
                taskEl.textContent = info.task;
            }
        });

        const workBadge = document.getElementById('workingCountBadge');
        if (workBadge) {
            workBadge.textContent = `${workingCount} / 6`;
        }
    }

    function renderContractsList(contracts) {
        const container = document.getElementById('contractsList');
        const badge = document.getElementById('contractsCountBadge');
        if (badge) {
            badge.textContent = String(Array.isArray(contracts) ? contracts.length : 0);
        }
        if (!container) return;

        if (!Array.isArray(contracts) || contracts.length === 0) {
            container.innerHTML = '<div class="empty-note">Поки немає записів у журналі контрактів.</div>';
            return;
        }

        container.innerHTML = contracts.map((c) => {
            const detailsItems = Array.isArray(c.details)
                ? c.details.map((d) => `<li>${escapeHtml(d)}</li>`).join('')
                : '';
            return `
                <div class="contract-card">
                    <div class="contract-head">
                        <span>${escapeHtml(c.from_bot || 'бот')} → ${escapeHtml(c.to_bots || 'бригада')}</span>
                        <span>${escapeHtml(c.timestamp || '')}</span>
                    </div>
                    <div class="contract-topic">${escapeHtml(c.topic || 'Оновлення контракту')}</div>
                    ${detailsItems ? `<ul class="contract-details">${detailsItems}</ul>` : ''}
                </div>
            `;
        }).join('');
    }

    function processIncomingLiveEvents(liveEvents) {
        if (!Array.isArray(liveEvents)) return;

        if (!state.initialPollDone) {
            // При першому завантаженні тихо фіксуємо наявні ID, додаємо останні до стрічки й оживляємо найсвіжіший
            liveEvents.forEach((evt) => {
                if (evt && evt.id) state.seenLiveIds.add(evt.id);
            });
            const recent = liveEvents.slice(-6);
            recent.forEach((evt) => {
                appendRadioLog({
                    fromId: normalizeBotId(evt.from_bot),
                    toId: normalizeBotId(evt.to_bot),
                    text: evt.text,
                    timeStr: evt.time,
                    isLive: true
                });
            });
            if (recent.length > 0) {
                const latest = recent[recent.length - 1];
                setTimeout(() => {
                    const fromId = normalizeBotId(latest.from_bot);
                    const toId = normalizeBotId(latest.to_bot);
                    const prof = BOT_PROFILES[fromId] || BOT_PROFILES.coordinator;
                    launchCablePulse(fromId, toId, prof.color, 580);
                    showSpeechBubble(fromId, toId, latest.text, { isLive: true, holdMs: 3800 });
                }, 450);
            }
            return;
        }

        const freshEvents = liveEvents.filter((evt) => evt && evt.id && !state.seenLiveIds.has(evt.id));
        freshEvents.forEach((evt, idx) => {
            state.seenLiveIds.add(evt.id);
            setTimeout(() => {
                playSingleExchange({
                    from: evt.from_bot,
                    to: evt.to_bot,
                    text: evt.text,
                    time: evt.time
                }, { isLive: true, holdMs: 3900 });
            }, idx * 1400);
        });
    }

    async function pollSquadState() {
        try {
            const data = (window.GarageAPI && typeof window.GarageAPI.getSquadState === 'function')
                ? await window.GarageAPI.getSquadState()
                : await fetch('/api/squad/state').then((r) => r.json());

            if (!data || !data.success) return;

            if (Array.isArray(data.bots)) {
                data.bots.forEach((bot) => {
                    if (bot && bot.id) {
                        state.botsById[bot.id] = bot;
                    }
                });
            }

            syncWorkbenchesFromState();

            if (Array.isArray(data.contracts)) {
                state.contracts = data.contracts;
                renderContractsList(data.contracts);
            }

            processIncomingLiveEvents(data.live_events);
            state.initialPollDone = true;

            // Статус гаража у верхній панелі
            if (data.garage) {
                const espDot = document.getElementById('espStatusDot');
                const espLbl = document.getElementById('espStatusLabel');
                if (espDot && espLbl) {
                    const online = Boolean(data.garage.esp32_online);
                    espDot.className = `mini-dot ${online ? 'online' : 'offline'}`;
                    espLbl.textContent = online ? 'ESP32: онлайн (SSOT)' : 'ESP32: черговий режим';
                }
                const llmBadge = document.getElementById('hqLlmBadge');
                if (llmBadge && data.garage.llm_model) {
                    llmBadge.textContent = data.garage.llm_model;
                }
            }

            const syncLbl = document.getElementById('syncTimeLabel');
            if (syncLbl) {
                const nowStr = new Date().toLocaleTimeString('uk-UA', { hour: '2-digit', minute: '2-digit', second: '2-digit' });
                syncLbl.textContent = `НАЖИВО • ${nowStr}`;
            }

            // Якщо відкрита модалка бота — оновимо її дані на льоту
            if (state.activeModalBotId) {
                populateModalContent(state.activeModalBotId);
            }
        } catch {
            const syncLbl = document.getElementById('syncTimeLabel');
            if (syncLbl) syncLbl.textContent = 'ОФЛАЙН ПОВТОР...';
        }
    }

    // -------------------------------------------------------------------------
    // Модалка деталей суббота при кліку на верстак
    // -------------------------------------------------------------------------
    function populateModalContent(botId) {
        const profile = BOT_PROFILES[botId] || BOT_PROFILES.coordinator;
        const card = state.botsById[botId] || {};

        const emojiEl = document.getElementById('modalBotEmoji');
        const titleEl = document.getElementById('modalBotTitle');
        const roleEl = document.getElementById('modalBotRole');
        const statusEl = document.getElementById('modalBotStatus');
        const updatedEl = document.getElementById('modalBotUpdated');
        const taskEl = document.getElementById('modalBotTask');
        const checkEl = document.getElementById('modalBotCheck');
        const noteEl = document.getElementById('modalBotNote');

        if (emojiEl) emojiEl.textContent = profile.emoji;
        if (titleEl) titleEl.textContent = `${profile.shortName} — ${profile.nickname}`;
        if (roleEl) roleEl.textContent = card.direction || profile.direction;

        const rawSt = String(card.raw_status || card.status || (botId === 'coordinator' ? 'НА ВАРТІ ШТАБУ' : 'IDLE'));
        const isWork = rawSt.toUpperCase().includes('WORK');
        if (statusEl) {
            statusEl.className = `bot-status-pill ${isWork ? 'working' : 'idle'}`;
            statusEl.textContent = rawSt;
        }
        if (updatedEl) updatedEl.textContent = card.last_updated || 'Щойно на зміні';
        if (taskEl) {
            taskEl.textContent = card.task || (botId === 'coordinator'
                ? 'Координує роботу всіх 6 субботів, стежить за контрактами CONTRACTS_SYNC.md та гарячою кавою.'
                : profile.direction);
        }
        if (checkEl) {
            checkEl.textContent = card.last_check || (botId === 'coordinator'
                ? 'Радар активний • Зв’язок зі всіма 6 верстаками стабільний'
                : 'Очікує планової перевірки ВТК');
        }
        if (noteEl) {
            noteEl.textContent = card.note || 'Працюємо злагоджено за правилами GEMINI.md: 100% українською та без хардкоду секретів.';
        }
    }

    function openBotModal(botId) {
        const backdrop = document.getElementById('botModalBackdrop');
        if (!backdrop) return;
        state.activeModalBotId = botId;
        populateModalContent(botId);
        backdrop.hidden = false;
    }

    function closeBotModal() {
        const backdrop = document.getElementById('botModalBackdrop');
        if (backdrop) backdrop.hidden = true;
        state.activeModalBotId = null;
    }

    // -------------------------------------------------------------------------
    // Ініціалізація подій та циклів цеху
    // -------------------------------------------------------------------------
    function initSquadArena() {
        shuffleDeck();
        drawBaseCables();

        window.addEventListener('resize', () => {
            drawBaseCables();
        });

        // Кнопки верхньої панелі керування
        const banterToggle = document.getElementById('banterToggle');
        if (banterToggle) {
            banterToggle.addEventListener('change', () => {
                state.banterEnabled = banterToggle.checked;
            });
        }

        const btnSparkDebate = document.getElementById('btnSparkDebate');
        if (btnSparkDebate) {
            btnSparkDebate.addEventListener('click', () => {
                state.sceneBusy = false;
                runDebateScene();
            });
        }

        const btnTriggerRush = document.getElementById('btnTriggerRush');
        if (btnTriggerRush) {
            btnTriggerRush.addEventListener('click', () => {
                triggerAllHandsRush();
            });
        }

        const btnQaInspect = document.getElementById('btnQaInspect');
        if (btnQaInspect) {
            btnQaInspect.addEventListener('click', () => {
                triggerQaInspection();
            });
        }

        const btnSoundToggle = document.getElementById('btnSoundToggle');
        if (btnSoundToggle) {
            btnSoundToggle.addEventListener('click', () => {
                state.soundEnabled = !state.soundEnabled;
                btnSoundToggle.setAttribute('aria-pressed', state.soundEnabled ? 'true' : 'false');
                btnSoundToggle.classList.toggle('sound-on', state.soundEnabled);
                const icon = document.getElementById('soundBtnIcon');
                if (icon) icon.textContent = state.soundEnabled ? '🔊' : '🔇';
                if (state.soundEnabled) {
                    playRadioBeep(820, 0.08);
                }
            });
        }

        // Перемикання вкладок правої панелі (Рація / Контракти)
        document.querySelectorAll('.side-tab').forEach((tabBtn) => {
            tabBtn.addEventListener('click', () => {
                const targetId = tabBtn.getAttribute('data-side-tab');
                document.querySelectorAll('.side-tab').forEach((b) => {
                    const active = b === tabBtn;
                    b.classList.toggle('active', active);
                    b.setAttribute('aria-selected', active ? 'true' : 'false');
                });
                document.querySelectorAll('.sidepanel-pane').forEach((pane) => {
                    pane.classList.toggle('active', pane.id === targetId);
                });
            });
        });

        const clearRadioBtn = document.getElementById('clearRadioBtn');
        if (clearRadioBtn) {
            clearRadioBtn.addEventListener('click', () => {
                const list = document.getElementById('radioFeedList');
                if (list) list.innerHTML = '';
            });
        }

        // Клік та клавіатура по верстаках і пульту Виконроба -> відкриває картку деталей
        document.querySelectorAll('[data-node-id]').forEach((nodeEl) => {
            const nodeId = nodeEl.getAttribute('data-node-id');
            nodeEl.addEventListener('click', () => openBotModal(nodeId));
            nodeEl.addEventListener('keydown', (ev) => {
                if (ev.key === 'Enter' || ev.key === ' ') {
                    ev.preventDefault();
                    openBotModal(nodeId);
                }
            });
        });

        // Керування модалкою
        const closeBtn = document.getElementById('closeBotModalBtn');
        const closeFooterBtn = document.getElementById('modalCloseFooterBtn');
        const backdrop = document.getElementById('botModalBackdrop');
        const pingBtn = document.getElementById('modalPingBotBtn');

        if (closeBtn) closeBtn.addEventListener('click', closeBotModal);
        if (closeFooterBtn) closeFooterBtn.addEventListener('click', closeBotModal);
        if (backdrop) {
            backdrop.addEventListener('click', (ev) => {
                if (ev.target === backdrop) closeBotModal();
            });
        }
        document.addEventListener('keydown', (ev) => {
            if (ev.key === 'Escape' && state.activeModalBotId) {
                closeBotModal();
            }
        });

        if (pingBtn) {
            pingBtn.addEventListener('click', () => {
                const targetId = state.activeModalBotId;
                closeBotModal();
                if (!targetId) return;
                if (targetId === 'coordinator') {
                    playSingleExchange({
                        from: 'coordinator',
                        to: 'all',
                        text: 'Перевірка зв’язку по Штабу! Усі верстаки чують мене чітко?',
                        slamMug: true
                    });
                } else {
                    const prof = BOT_PROFILES[targetId];
                    runDebateScene([
                        {
                            from: 'coordinator',
                            to: targetId,
                            text: `${prof ? prof.nickname : targetId}, виходь на зв’язок по рації! Як обстановка на верстаку?`,
                            slamMug: true
                        },
                        {
                            from: targetId,
                            to: 'coordinator',
                            text: 'На зв’язку, Шефе! Інструмент налаштований, контракти під контролем, працюємо на 100%!'
                        }
                    ]);
                }
            });
        }

        // Перше опитування стану + регулярний цикл кожні 3 секунди
        pollSquadState();
        setInterval(pollSquadState, 3000);

        // Автоматичний «Гаражний движ» кожні 4.5 секунди, коли немає активної сцени
        setInterval(() => {
            if (state.banterEnabled && !state.sceneBusy && !state.rushActive) {
                runDebateScene();
            }
        }, 4500);

        // Повторне перемалювання кабелів після стабілізації шрифтів та верстки
        setTimeout(drawBaseCables, 250);
    }

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', initSquadArena);
    } else {
        initSquadArena();
    }
})();
