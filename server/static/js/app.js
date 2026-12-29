// Auto-attach CSRF token & unified session headers to mutating requests & handle 401 unauth
(function() {
    const origFetch = window.fetch;
    window.fetch = function(url, options = {}) {
        const reqMethod = (options && options.method ? options.method : 'GET').toUpperCase();
        const isMutating = ['POST', 'PUT', 'DELETE', 'PATCH'].includes(reqMethod);
        if (isMutating) {
            const csrfToken = sessionStorage.getItem('sg_csrf_token');
            if (csrfToken) {
                if (!options.headers) {
                    options.headers = {};
                }
                if (options.headers instanceof Headers) {
                    if (!options.headers.has('X-CSRF-Token')) {
                        options.headers.set('X-CSRF-Token', csrfToken);
                    }
                } else if (!options.headers['X-CSRF-Token']) {
                    options.headers['X-CSRF-Token'] = csrfToken;
                }
            }
        }
        return origFetch(url, options).then(response => {
            if (
                response.status === 401 &&
                typeof url === 'string' &&
                !url.includes('/api/admin/verify') &&
                !url.includes('/api/admin/login') &&
                !url.includes('/api/csrf')
            ) {
                sessionStorage.removeItem('sg_admin_auth');
                sessionStorage.removeItem('sg_csrf_token');
                if (isMutating) {
                    window.dispatchEvent(new CustomEvent('sg:auth-required', { detail: { url } }));
                }
            }
            return response;
        });
    };
})();

document.addEventListener('DOMContentLoaded', () => {
    // DOM Elements - Console
    const commandForm = document.getElementById('commandForm');
    const commandInput = document.getElementById('commandInput');
    const executeBtn = document.getElementById('executeBtn');
    const voiceBtn = document.getElementById('voiceBtn');
    const voiceListeningBar = document.getElementById('voiceListeningBar');
    const voiceHint = document.getElementById('voiceHint');
    const ttsToggleBtn = document.getElementById('ttsToggleBtn');
    const ttsIcon = document.getElementById('ttsIcon');
    const history = document.getElementById('history');
    const loadingIndicator = document.getElementById('loadingIndicator');
    const clearBtn = document.getElementById('clearBtn');
    const statusDot = document.getElementById('statusDot');
    const statusText = document.getElementById('statusText');
    const welcomeTime = document.getElementById('welcomeTime');
    const quickBtns = document.querySelectorAll('.quick-btn');

    // Sidebar & Telemetry badges
    const telLight = document.getElementById('telLight');
    const telTemp = document.getElementById('telTemp');
    const telHumFloor1 = document.getElementById('telHumFloor1');
    const telHumFloor2 = document.getElementById('telHumFloor2');
    const telHumBasement = document.getElementById('telHumBasement');
    const telBat = document.getElementById('telBat');
    const sidebarProjBadge = document.getElementById('sidebarProjBadge');
    const sidebarJblBadge = document.getElementById('sidebarJblBadge');

    // Floor Climate Cards in Charts Tab
    const chartCardTemp = document.getElementById('chartCardTemp');
    const chartCardHumF1 = document.getElementById('chartCardHumF1');
    const chartCardTempSub = document.getElementById('chartCardTempSub');
    const badgeFloor1 = document.getElementById('badgeFloor1');

    const chartCardTempF2 = document.getElementById('chartCardTempF2');
    const chartCardHumF2 = document.getElementById('chartCardHumF2');
    const chartCardSubF2 = document.getElementById('chartCardSubF2');
    const badgeFloor2 = document.getElementById('badgeFloor2');

    const chartCardTempFB = document.getElementById('chartCardTempFB');
    const chartCardHumFB = document.getElementById('chartCardHumFB');
    const chartCardSubFB = document.getElementById('chartCardSubFB');
    const badgeBasement = document.getElementById('badgeBasement');

    const telTempFloor2 = document.getElementById('telTempFloor2');
    const telTempBasement = document.getElementById('telTempBasement');
    const refreshChartBtn = document.getElementById('refreshChartBtn');

    // Media Hub Elements
    const mediaGrid = document.getElementById('mediaGrid');
    const refreshMediaBtn = document.getElementById('refreshMediaBtn');
    const streamForm = document.getElementById('streamForm');
    const streamInput = document.getElementById('streamInput');
    const projOnlineBadge = document.getElementById('projOnlineBadge');
    const projIpText = document.getElementById('projIpText');
    const projPauseBtn = document.getElementById('projPauseBtn');
    const projResumeBtn = document.getElementById('projResumeBtn');
    const projStopBtn = document.getElementById('projStopBtn');
    const projMirrorBtn = document.getElementById('projMirrorBtn');

    // JBL Speaker Elements
    const jblOnlineBadge = document.getElementById('jblOnlineBadge');
    const jblStatusText = document.getElementById('jblStatusText');
    const jblConnectBtn = document.getElementById('jblConnectBtn');
    const jblPauseBtn = document.getElementById('jblPauseBtn');
    const jblResumeBtn = document.getElementById('jblResumeBtn');
    const jblStopBtn = document.getElementById('jblStopBtn');

    // Radio Elements (Full Page)
    const fullRadioStationsContainer = document.getElementById('fullRadioStationsContainer');
    const fullRadioSearchInput = document.getElementById('fullRadioSearchInput');
    const fullBtnRadioSearch = document.getElementById('fullBtnRadioSearch');
    const fullBtnRadioReset = document.getElementById('fullBtnRadioReset');
    const fullRadioStatusText = document.getElementById('fullRadioStatusText');
    let fullActiveRadioUrl = null;

    // Media Filter & Cleanup Elements
    const filterAllMediaBtn = document.getElementById('filterAllMediaBtn');
    const filterFilesBtn = document.getElementById('filterFilesBtn');
    const filterStreamsBtn = document.getElementById('filterStreamsBtn');
    const cleanupStreamsBtn = document.getElementById('cleanupStreamsBtn');
    let currentMediaFilter = 'all'; // 'all' | 'files' | 'streams'
    let rawMediaList = [];

    // Tab Navigation
    const tabBtns = document.querySelectorAll('.tab-btn');
    const tabPanes = document.querySelectorAll('.tab-pane');

    let ttsEnabled = true;
    let isListening = false;
    let isSpeakingApp = false;
    let isProcessingApp = false;
    let recognition = null;
    let telemetryChart = null;
    let speakerIsConnected = false;
    let speakerActiveName = 'Bluetooth-колонку';
    let isAppScrubbing = false;
    let lastAuthPromptTs = 0;

    window.addEventListener('sg:auth-required', () => {
        const now = Date.now();
        if (now - lastAuthPromptTs > 3000) {
            lastAuthPromptTs = now;
            appendEntry('system', '🔒 Потрібна PIN-авторизація адміністратора. Перейдіть у вкладку «Адмінка» для входу.');
        }
        const adminBtn = document.getElementById('adminTabBtn');
        if (adminBtn && !adminBtn.classList.contains('active')) {
            adminBtn.click();
        } else {
            checkAdminState();
        }
        const pinInput = document.getElementById('adminPinInput');
        if (pinInput) {
            setTimeout(() => pinInput.focus(), 50);
        }
    });

    sessionStorage.setItem('sg_admin_auth', 'true');
    fetch('/api/csrf')
        .then(res => res.ok ? res.json() : null)
        .then(d => {
            if (d && d.csrf_token) {
                sessionStorage.setItem('sg_csrf_token', d.csrf_token);
            }
            sessionStorage.setItem('sg_admin_auth', 'true');
        })
        .catch(() => {});

    if (welcomeTime) {
        welcomeTime.textContent = new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
    }

    // --- TAB SWITCHING & UNIFIED NAVIGATION ---
    const appSidebar = document.getElementById('appSidebar');
    const sidebarOverlay = document.getElementById('sidebarOverlay');
    const mobileMenuBtn = document.getElementById('mobileMenuBtn');
    const sidebarNavItems = document.querySelectorAll('.nav-item[data-nav-tab]');
    const mobileNavBtns = document.querySelectorAll('.mobile-nav-btn[data-mob-tab]');

    function closeMobileSidebar() {
        if (appSidebar) appSidebar.classList.remove('is-open');
        if (sidebarOverlay) sidebarOverlay.classList.remove('is-open');
    }

    function activateMainTab(targetTab, focusTargetId = null) {
        if (!targetTab) return;
        tabBtns.forEach(b => {
            const isMatch = b.getAttribute('data-tab') === targetTab;
            b.classList.toggle('active', isMatch);
            b.setAttribute('aria-selected', isMatch ? 'true' : 'false');
        });
        tabPanes.forEach(p => {
            p.classList.toggle('active', p.id === targetTab);
        });
        sidebarNavItems.forEach(item => {
            const itemTab = item.getAttribute('data-nav-tab');
            const itemFocus = item.getAttribute('data-focus-target') || null;
            const isMatch = focusTargetId
                ? (itemTab === targetTab && itemFocus === focusTargetId)
                : (itemTab === targetTab && !itemFocus);
            item.classList.toggle('active', isMatch);
        });
        mobileNavBtns.forEach(btn => {
            const mTab = btn.getAttribute('data-mob-tab');
            const mFocus = btn.getAttribute('data-focus-target') || null;
            const isMatch = focusTargetId
                ? (mTab === targetTab && mFocus === focusTargetId)
                : (mTab === targetTab && !mFocus);
            btn.classList.toggle('active', isMatch);
        });

        closeMobileSidebar();

        if (targetTab === 'chartsTab') {
            initOrUpdateChart();
        } else if (targetTab === 'mediaTab') {
            loadMediaList();
            updateProjectorStatus();
            loadFullRadioStations();
            loadYTMusicPlaylists();
            updateSpeakerStatus();
        } else if (targetTab === 'adminTab') {
            checkAdminState();
        }

        if (focusTargetId) {
            setTimeout(() => {
                const el = document.getElementById(focusTargetId);
                if (el) {
                    el.scrollIntoView({ behavior: 'smooth', block: 'center' });
                }
            }, 60);
        }
    }

    tabBtns.forEach(btn => {
        btn.addEventListener('click', () => {
            activateMainTab(btn.getAttribute('data-tab'));
        });
    });

    sidebarNavItems.forEach(item => {
        item.addEventListener('click', () => {
            activateMainTab(item.getAttribute('data-nav-tab'), item.getAttribute('data-focus-target'));
        });
    });

    mobileNavBtns.forEach(btn => {
        btn.addEventListener('click', () => {
            activateMainTab(btn.getAttribute('data-mob-tab'), btn.getAttribute('data-focus-target'));
        });
    });

    document.querySelectorAll('[data-jump-tab]').forEach(el => {
        el.addEventListener('click', () => {
            activateMainTab(el.getAttribute('data-jump-tab'), el.getAttribute('data-focus-target'));
        });
        if (el.getAttribute('role') === 'button') {
            el.addEventListener('keydown', (e) => {
                if (e.key === 'Enter' || e.key === ' ') {
                    e.preventDefault();
                    activateMainTab(el.getAttribute('data-jump-tab'), el.getAttribute('data-focus-target'));
                }
            });
        }
    });

    document.querySelectorAll('[data-focus-target]:not([data-nav-tab]):not([data-mob-tab]):not([data-jump-tab])').forEach(el => {
        el.addEventListener('click', () => {
            activateMainTab('overviewTab', el.getAttribute('data-focus-target'));
        });
    });

    const sidebarBrandTrigger = document.getElementById('sidebarBrandTrigger');
    if (sidebarBrandTrigger) {
        sidebarBrandTrigger.addEventListener('click', () => activateMainTab('overviewTab'));
    }

    if (mobileMenuBtn) {
        mobileMenuBtn.addEventListener('click', () => {
            if (appSidebar) appSidebar.classList.toggle('is-open');
            if (sidebarOverlay) sidebarOverlay.classList.toggle('is-open');
        });
    }
    if (sidebarOverlay) {
        sidebarOverlay.addEventListener('click', closeMobileSidebar);
    }

    // Header Live Clock & Fullscreen Button
    const headerClock = document.getElementById('headerClock');
    function updateHeaderClock() {
        if (!headerClock) return;
        const now = new Date();
        const hh = String(now.getHours()).padStart(2, '0');
        const mm = String(now.getMinutes()).padStart(2, '0');
        const datePart = now.toLocaleDateString('uk-UA', { day: 'numeric', month: 'long' }).toUpperCase();
        headerClock.textContent = `${hh}:${mm} · ${datePart}`;
    }
    updateHeaderClock();
    setInterval(updateHeaderClock, 15000);

    const headerFullscreenBtn = document.getElementById('headerFullscreenBtn');
    if (headerFullscreenBtn) {
        headerFullscreenBtn.addEventListener('click', () => {
            if (!document.fullscreenElement) {
                document.documentElement.requestFullscreen().catch(() => {});
            } else if (document.exitFullscreen) {
                document.exitFullscreen().catch(() => {});
            }
        });
    }

    if (window.location.hash === '#admin' || window.location.hash === '#adminTab') {
        activateMainTab('adminTab');
    } else if (window.location.hash === '#console' || window.location.hash === '#consoleTab') {
        activateMainTab('consoleTab');
    } else if (window.location.hash === '#charts' || window.location.hash === '#chartsTab') {
        activateMainTab('chartsTab');
    } else if (window.location.hash === '#media' || window.location.hash === '#mediaTab') {
        activateMainTab('mediaTab');
    }

    // --- HEALTH CHECK ---
    function checkHealth() {
        fetch('/health')
            .then(res => res.json())
            .then(data => {
                if (data.status === 'ok') {
                    if (statusDot) statusDot.className = 'status-dot online';
                    if (statusText) statusText.textContent = 'СИСТЕМА АКТИВНА';
                } else {
                    if (statusDot) statusDot.className = 'status-dot offline';
                    if (statusText) statusText.textContent = 'ЗБІЙ СЕРВЕРА';
                }
            })
            .catch(() => {
                if (statusDot) statusDot.className = 'status-dot offline';
                if (statusText) statusText.textContent = 'НЕМАЄ ЗВ\'ЯЗКУ';
            });
    }

    // --- INVERTER WIDGET ---
    const refreshInverterBtn = document.getElementById('refreshInverterBtn');

    function renderInverterStatus(inv) {
        const onlineBadge = document.getElementById('invOnlineBadge');
        const gridBadge = document.getElementById('invGridBadge');
        const batText = document.getElementById('invBatText');
        const batBar = document.getElementById('invBatBar');
        const pvPower = document.getElementById('invPvPower');
        const loadPower = document.getElementById('invLoadPower');
        const chargeDischarge = document.getElementById('invChargeDischarge');
        const invTemp = document.getElementById('invTemp');
        const subStatus = document.getElementById('invSubStatus');
        const invDonutArc = document.getElementById('invDonutArc');
        const invDonutPct = document.getElementById('invDonutPct');
        const kpiPvVal = document.getElementById('kpiPvVal');
        const kpiPvSub = document.getElementById('kpiPvSub');
        const sbInvStatus = document.getElementById('sbInvStatus');
        if (!onlineBadge) return;

        const isEnabled = !inv || inv.enabled !== false;
        const isOnline = Boolean(inv && inv.online);

        const updateDonut = (pct, isLow) => {
            if (window.SmartGarageHUD && typeof window.SmartGarageHUD.updateBatteryDonut === 'function') {
                window.SmartGarageHUD.updateBatteryDonut(invDonutArc, invDonutPct, pct, isLow);
            } else if (invDonutPct) {
                invDonutPct.textContent = (pct !== null && pct !== undefined) ? `${Math.round(pct)}%` : '--%';
            }
        };

        if (!inv || !isEnabled) {
            onlineBadge.textContent = 'Вимкнено';
            onlineBadge.className = 'val-badge';
            updateDonut(null, false);
            if (kpiPvVal) kpiPvVal.textContent = '-- Вт';
            if (kpiPvSub) kpiPvSub.textContent = 'інвертор · вимкнено';
            if (sbInvStatus) {
                sbInvStatus.textContent = 'вимкнено';
                sbInvStatus.className = '';
            }
            if (gridBadge) {
                gridBadge.textContent = 'Мережа 220В: --';
                gridBadge.className = 'inv-v';
            }
            if (batText) batText.textContent = '-- % (-- В)';
            if (batBar) {
                batBar.style.width = '0%';
                batBar.className = 'battery-linear-fill inverter-progress-fill';
            }
            if (pvPower) pvPower.textContent = '-- Вт';
            if (loadPower) loadPower.textContent = '-- Вт';
            if (chargeDischarge) {
                chargeDischarge.textContent = '-- Вт';
                chargeDischarge.className = '';
            }
            if (invTemp) invTemp.textContent = '-- °C';
            if (subStatus) subStatus.textContent = (inv && inv.error) ? inv.error : 'Моніторинг інвертора вимкнено';
            return;
        }

        if (!isOnline) {
            onlineBadge.textContent = 'Офлайн';
            onlineBadge.className = 'val-badge danger';
            updateDonut(null, true);
            if (kpiPvVal) kpiPvVal.textContent = '-- Вт';
            if (kpiPvSub) kpiPvSub.textContent = 'інвертор · офлайн';
            if (sbInvStatus) {
                sbInvStatus.textContent = 'офлайн';
                sbInvStatus.className = 'is-offline';
            }
            if (gridBadge) {
                gridBadge.textContent = 'Невідомо';
                gridBadge.className = 'inv-v';
            }
            if (batText) batText.textContent = '-- % (-- В)';
            if (batBar) {
                batBar.style.width = '0%';
                batBar.className = 'battery-linear-fill inverter-progress-fill';
            }
            if (pvPower) pvPower.textContent = '-- Вт';
            if (loadPower) loadPower.textContent = '-- Вт';
            if (chargeDischarge) {
                chargeDischarge.textContent = '-- Вт';
                chargeDischarge.className = '';
            }
            if (invTemp) invTemp.textContent = '-- °C';
            if (subStatus) subStatus.textContent = inv.error || inv.status_text || 'Немає зв\'язку з інвертором';
            return;
        }

        onlineBadge.textContent = 'Онлайн';
        onlineBadge.className = 'val-badge active';
        if (sbInvStatus) {
            sbInvStatus.textContent = 'онлайн';
            sbInvStatus.className = 'is-online';
        }

        if (gridBadge) {
            if (inv.grid_available) {
                const gv = (inv.grid_voltage !== null && inv.grid_voltage !== undefined)
                    ? ` · ${Number(inv.grid_voltage).toFixed(0)} В` : '';
                gridBadge.textContent = `активна${gv}`;
                gridBadge.className = 'inv-v text-ok';
            } else {
                gridBadge.textContent = 'відсутня';
                gridBadge.className = 'inv-v text-amber';
            }
        }

        const hasSoc = inv.battery_soc !== null && inv.battery_soc !== undefined;
        const socVal = hasSoc ? Math.max(0, Math.min(100, Number(inv.battery_soc))) : 0;
        const isLowBat = Boolean(hasSoc && (inv.low_battery || socVal <= 20));
        updateDonut(hasSoc ? socVal : null, isLowBat);

        const batVStr = (inv.battery_voltage !== null && inv.battery_voltage !== undefined)
            ? `${Number(inv.battery_voltage).toFixed(1)} V` : '-- V';
        if (batText) batText.textContent = batVStr;
        if (batBar) {
            batBar.style.width = hasSoc ? `${socVal}%` : '0%';
            let barClass = 'battery-linear-fill inverter-progress-fill';
            const isDischarging = Number(inv.discharge_power || 0) > 0;
            if (isLowBat) {
                barClass += ' low';
            } else if (hasSoc && socVal <= 50) {
                barClass += ' medium';
            } else if (isDischarging) {
                barClass += ' discharging';
            }
            batBar.className = barClass;
        }

        const fmtPower = (watts) => {
            const w = Number(watts || 0);
            if (Math.abs(w) >= 1000) return `${(w / 1000).toFixed(2)} кВт`;
            return `${Math.round(w)} Вт`;
        };

        if (pvPower) {
            if (inv.pv1_power !== null && inv.pv1_power !== undefined || inv.pv2_power !== null && inv.pv2_power !== undefined) {
                const totalPv = Number(inv.pv1_power || 0) + Number(inv.pv2_power || 0);
                const formattedPv = fmtPower(totalPv);
                pvPower.textContent = formattedPv;
                pvPower.className = totalPv > 0 ? 'inv-v text-cyan' : 'inv-v';
                pvPower.title = `PV1: ${inv.pv1_power ?? 0} Вт, PV2: ${inv.pv2_power ?? 0} Вт`;
                if (kpiPvVal) kpiPvVal.textContent = formattedPv;
                if (kpiPvSub) kpiPvSub.textContent = 'інвертор · онлайн';
            } else {
                pvPower.textContent = '-- Вт';
                pvPower.className = 'inv-v';
                if (kpiPvVal) kpiPvVal.textContent = '-- Вт';
                if (kpiPvSub) kpiPvSub.textContent = 'інвертор · онлайн';
            }
        }

        if (loadPower) {
            const ld = inv.eps_power ?? inv.inv_power;
            if (ld !== null && ld !== undefined) {
                loadPower.textContent = fmtPower(ld);
            } else {
                loadPower.textContent = '-- Вт';
            }
        }

        if (chargeDischarge) {
            const chg = Number(inv.charge_power || 0);
            const dchg = Number(inv.discharge_power || 0);
            if (chg > 0) {
                chargeDischarge.textContent = `+${chg} Вт (заряд)`;
                chargeDischarge.className = 'text-ok';
            } else if (dchg > 0) {
                chargeDischarge.textContent = `-${dchg} Вт (розряд)`;
                chargeDischarge.className = 'text-amber';
            } else if (inv.charge_power !== null || inv.discharge_power !== null) {
                chargeDischarge.textContent = '0 Вт';
                chargeDischarge.className = '';
            } else {
                chargeDischarge.textContent = '-- Вт';
                chargeDischarge.className = '';
            }
        }

        if (invTemp) {
            const tempVal = inv.temp_inner ?? inv.temp_rad1 ?? inv.temp_rad2;
            if (tempVal !== null && tempVal !== undefined) {
                invTemp.textContent = `${tempVal} °C`;
                invTemp.title = `Всередині: ${inv.temp_inner ?? '--'}°C, Радіатор 1: ${inv.temp_rad1 ?? '--'}°C, Радіатор 2: ${inv.temp_rad2 ?? '--'}°C`;
            } else {
                invTemp.textContent = '-- °C';
            }
        }

        if (subStatus) {
            const statusLabel = inv.status_text || 'Робота в нормі';
            let timeLabel = '';
            if (inv.last_updated_iso) {
                const parsed = new Date(inv.last_updated_iso);
                if (!Number.isNaN(parsed.getTime())) {
                    timeLabel = ` • ${parsed.toLocaleTimeString('uk-UA', { hour: '2-digit', minute: '2-digit', second: '2-digit' })}`;
                }
            }
            subStatus.textContent = `${statusLabel}${timeLabel}`;
        }
    }

    if (refreshInverterBtn) {
        refreshInverterBtn.addEventListener('click', () => {
            refreshInverterBtn.disabled = true;
            const req = (window.GarageAPI && typeof window.GarageAPI.getInverter === 'function')
                ? window.GarageAPI.getInverter(true)
                : fetch('/api/inverter?refresh=1').then(r => r.json());
            req.then(data => {
                if (data) {
                    renderInverterStatus(data.inverter || data);
                }
            }).catch(() => {}).finally(() => {
                refreshInverterBtn.disabled = false;
            });
        });
    }

    // --- TELEMETRY CHECK ---
    function updateTelemetry() {
        fetch('/api/garage/state')
            .then(res => res.json())
            .then(data => {
                if (data.success && data.state) {
                    const s = data.state;
                    if (telLight) {
                        if (s.relays_installed === false) {
                            telLight.textContent = 'Очікує реле';
                            telLight.className = 'val-badge';
                            telLight.title = 'Реле світла фізично ще не підключено';
                        } else {
                            telLight.textContent = s.light ? 'Увімкнено' : 'Вимкнено';
                            telLight.className = s.light ? 'val-badge active' : 'val-badge';
                        }
                    }
                    // Floors & Multi-sensor climate
                    const floors = s.floors || {};
                    const f1 = floors.floor1 || {};
                    const f2 = floors.floor2 || {};
                    const fb = floors.basement || {};

                    // Helper to render telemetry per floor with strict freshness rules
                    const renderFloorUi = (floorObj, defaultName, elTelTemp, elTelHum, elCardTemp, elCardHum, elCardSub, elBadge, cardEl) => {
                        const isInstalled = floorObj && floorObj.installed !== false;
                        const status = floorObj ? (floorObj.status || (floorObj.online ? 'online' : (floorObj.is_stale ? 'stale' : 'offline'))) : 'never_seen';
                        const isOnline = status === 'online' && floorObj && floorObj.current_temperature !== null && floorObj.current_temperature !== undefined;
                        const lastTemp = floorObj ? (floorObj.last_known_temperature ?? floorObj.temperature) : null;
                        const lastHum = floorObj ? (floorObj.last_known_humidity ?? floorObj.humidity) : null;
                        const lastTime = floorObj ? (floorObj.last_updated_time || '--:--') : '--:--';
                        const lastRel = floorObj ? (floorObj.last_updated_relative || '') : '';
                        const srcName = floorObj && floorObj.source_name ? floorObj.source_name : 'BLE';
                        const batStr = '';

                        let tempText = '-- °C';
                        let humText = '-- %';
                        let badgeText = 'Офлайн';
                        let badgeClass = 'floor-badge warning';
                        let subText = 'Очікує даних';
                        let tooltip = defaultName;

                        if (!isInstalled || status === 'not_installed') {
                            tempText = '-- °C';
                            humText = '-- %';
                            badgeText = 'Датчик не встановлено';
                            badgeClass = 'floor-badge';
                            subText = 'Датчик не встановлено';
                            tooltip = `${defaultName}: датчик не встановлено`;
                        } else if (isOnline) {
                            tempText = `${Number(floorObj.current_temperature).toFixed(1)} °C`;
                            humText = (floorObj.current_humidity !== null && floorObj.current_humidity !== undefined)
                                ? `${Number(floorObj.current_humidity).toFixed(0)} %` : '-- %';
                            badgeText = 'Актуально';
                            badgeClass = 'floor-badge active';
                            subText = `Актуально • ${lastTime}`;
                            tooltip = `${defaultName}: Актуально (${srcName}) • Оновлено о ${lastTime}`;
                        } else if (status === 'stale') {
                            tempText = lastTemp !== null ? `${Number(lastTemp).toFixed(1)} °C` : '-- °C';
                            humText = lastHum !== null ? `${Number(lastHum).toFixed(0)} %` : '-- %';
                            badgeText = 'Дані застаріли';
                            badgeClass = 'floor-badge warning';
                            const lastValStr = lastTemp !== null ? ` (ост. ${Number(lastTemp).toFixed(1)} °C)` : '';
                            subText = `Дані застаріли${lastValStr} • ${lastRel || lastTime}`;
                            tooltip = `${defaultName}: Дані застаріли (${srcName}) • Останній вимір: ${lastTemp !== null ? Number(lastTemp).toFixed(1) + ' °C о ' : ''}${lastTime}`;
                        } else if (status === 'offline') {
                            tempText = lastTemp !== null ? `${Number(lastTemp).toFixed(1)} °C` : '-- °C';
                            humText = lastHum !== null ? `${Number(lastHum).toFixed(0)} %` : '-- %';
                            badgeText = 'Офлайн';
                            badgeClass = 'floor-badge warning';
                            const lastValStr = lastTemp !== null ? ` (${Number(lastTemp).toFixed(1)} °C)` : '';
                            subText = `Офлайн — останній вимір ${lastTime}${lastValStr}`;
                            tooltip = `${defaultName}: Офлайн (${srcName}) • Останній вимір: ${lastTime}`;
                        } else {
                            // never_seen
                            tempText = '-- °C';
                            humText = '-- %';
                            badgeText = 'Очікує даних';
                            badgeClass = 'floor-badge';
                            subText = 'Дані ще не надходили';
                            tooltip = `${defaultName}: очікування зв'язку з датчиком`;
                        }

                        if (elTelTemp) {
                            elTelTemp.textContent = tempText;
                            elTelTemp.title = tooltip;
                            elTelTemp.className = isOnline ? 'val-badge active hoverable' : 'val-badge hoverable';
                        }
                        if (elTelHum) {
                            elTelHum.textContent = humText;
                            elTelHum.title = `${defaultName}: вологість ${humText}`;
                            elTelHum.className = isOnline ? 'val-badge active hoverable' : 'val-badge hoverable';
                        }
                        if (elCardTemp) {
                            elCardTemp.textContent = tempText;
                            elCardTemp.title = tooltip;
                        }
                        if (elCardHum) {
                            elCardHum.textContent = humText;
                            elCardHum.title = `${defaultName}: вологість ${humText}`;
                        }
                        if (elCardSub) {
                            elCardSub.textContent = subText;
                        }
                        if (elBadge) {
                            elBadge.textContent = badgeText;
                            elBadge.className = badgeClass;
                        }
                        if (cardEl) {
                            cardEl.classList.toggle('is-stale', status === 'stale');
                        }
                    };

                    const floorCard1 = document.getElementById('floorCard1');
                    const floorCard2 = document.getElementById('floorCard2');
                    const floorCardBasement = document.getElementById('floorCardBasement');

                    renderFloorUi(f1, '1-й поверх (Гараж)', telTemp, telHumFloor1, chartCardTemp, chartCardHumF1, chartCardTempSub, badgeFloor1, floorCard1);
                    renderFloorUi(f2, '2-й поверх', telTempFloor2, telHumFloor2, chartCardTempF2, chartCardHumF2, chartCardSubF2, badgeFloor2, floorCard2);
                    renderFloorUi(fb, 'Підвал', telTempBasement, telHumBasement, chartCardTempFB, chartCardHumFB, chartCardSubFB, badgeBasement, floorCardBasement);

                    // --- OVERVIEW COMMAND CENTER SYNC (Honest Live Data) ---
                    const formatFloorOverview = (floorObj) => {
                        const installed = floorObj && floorObj.installed !== false;
                        const status = floorObj ? (floorObj.status || (floorObj.online ? 'online' : (floorObj.is_stale ? 'stale' : 'offline'))) : 'never_seen';
                        const isOnline = status === 'online' && floorObj && floorObj.current_temperature !== null && floorObj.current_temperature !== undefined;
                        const lastT = floorObj ? (floorObj.last_known_temperature ?? floorObj.temperature) : null;
                        const lastH = floorObj ? (floorObj.last_known_humidity ?? floorObj.humidity) : null;
                        if (!installed || status === 'not_installed') {
                            return { temp: '— °C', kpi: 'не встановлено', sub: 'датчик не встановлено', mapSub: 'датчик не встановлено', isAmber: true, isOnline: false };
                        }
                        if (isOnline) {
                            const t = `${Number(floorObj.current_temperature).toFixed(1)}°`;
                            const h = (floorObj.current_humidity !== null && floorObj.current_humidity !== undefined) ? `вологість ${Math.round(Number(floorObj.current_humidity))}%` : 'свіже';
                            const hShort = (floorObj.current_humidity !== null && floorObj.current_humidity !== undefined) ? `${Math.round(Number(floorObj.current_humidity))}% · свіже` : 'BLE · свіже';
                            return { temp: `${Number(floorObj.current_temperature).toFixed(1)} °C`, kpi: t, sub: h, shortSub: hShort, mapSub: `${t} · ${hShort}`, isAmber: false, isOnline: true };
                        }
                        if (status === 'stale') {
                            const t = lastT !== null ? `${Number(lastT).toFixed(1)}°` : '-- °C';
                            return { temp: lastT !== null ? `${Number(lastT).toFixed(1)} °C` : '-- °C', kpi: t, sub: 'застарілі дані', shortSub: 'BLE · застарілі', mapSub: `${t} · застарілі`, isAmber: true, isOnline: false };
                        }
                        if (status === 'offline') {
                            const t = lastT !== null ? `${Number(lastT).toFixed(1)}°` : '-- °C';
                            return { temp: lastT !== null ? `${Number(lastT).toFixed(1)} °C` : '-- °C', kpi: t, sub: 'offline', shortSub: 'BLE · offline', mapSub: `${t} · offline`, isAmber: true, isOnline: false };
                        }
                        return { temp: '-- °C', kpi: '-- °C', sub: 'очікує даних', shortSub: 'очікує даних', mapSub: 'очікує даних', isAmber: false, isOnline: false };
                    };

                    const ovF1 = formatFloorOverview(f1);
                    const ovF2 = formatFloorOverview(f2);
                    const ovFb = formatFloorOverview(fb);

                    const setEl = (id, text, clsToggleAmber = null) => {
                        const el = document.getElementById(id);
                        if (!el) return;
                        el.textContent = text;
                        if (clsToggleAmber !== null) {
                            el.classList.toggle('is-amber', Boolean(clsToggleAmber));
                        }
                    };

                    // 4 KPI Cards
                    setEl('kpiF2Temp', ovF2.kpi, ovF2.isAmber && ovF2.kpi === '-- °C');
                    setEl('kpiF2Sub', ovF2.sub);
                    setEl('kpiFbTemp', ovFb.kpi, ovFb.isAmber && ovFb.kpi === '-- °C');
                    setEl('kpiFbSub', ovFb.shortSub || ovFb.sub);
                    setEl('kpiF1Val', ovF1.kpi, ovF1.isAmber);
                    setEl('kpiF1Sub', ovF1.isAmber ? 'немає даних' : (ovF1.shortSub || ovF1.sub));

                    // 3D Garage Blueprint Callouts
                    setEl('mapCalloutF2Sub', ovF2.mapSub, ovF2.isAmber);
                    setEl('mapCalloutFbSub', ovFb.mapSub, ovFb.isAmber);
                    setEl('mapCalloutF1Sub', ovF1.mapSub, ovF1.isAmber);

                    // Climate by Levels Mini Cards
                    setEl('ovClimF1Val', ovF1.temp);
                    setEl('ovClimF1Sub', ovF1.shortSub || ovF1.sub, ovF1.isAmber);
                    setEl('ovClimF2Val', ovF2.temp);
                    setEl('ovClimF2Sub', ovF2.shortSub || ovF2.sub, ovF2.isAmber);
                    setEl('ovClimFbVal', ovFb.temp);
                    setEl('ovClimFbSub', ovFb.shortSub || ovFb.sub, ovFb.isAmber);

                    // Sidebar Device Link & Mobile Pills
                    const esp = s.esp32 || {};
                    const espOnline = !!(esp.online !== undefined ? esp.online : (s.online && s.transport !== 'none'));
                    const sbEsp = document.getElementById('sbEspStatus');
                    if (sbEsp) {
                        sbEsp.textContent = espOnline ? 'онлайн' : 'офлайн';
                        sbEsp.className = espOnline ? 'is-online' : 'is-offline';
                    }
                    const bleOnlineCnt = (ovF2.isOnline ? 1 : 0) + (ovFb.isOnline ? 1 : 0);
                    const sbBle = document.getElementById('sbBleStatus');
                    if (sbBle) {
                        sbBle.textContent = `${bleOnlineCnt} з 2`;
                        sbBle.className = bleOnlineCnt === 2 ? 'is-online' : (bleOnlineCnt === 1 ? 'is-warn' : 'is-offline');
                    }
                    const rfData = s.rf || (esp && esp.rf_diagnostics) || {};
                    const rfMode = rfData.marc_state_name || (espOnline ? 'RX' : '--');
                    const sbRf = document.getElementById('sbRfStatus');
                    if (sbRf) {
                        sbRf.textContent = rfMode;
                        sbRf.className = rfMode === 'RX' ? 'is-online' : '';
                    }
                    const mapDot = document.getElementById('mapTelemetryDot');
                    const mapTxt = document.getElementById('mapTelemetryText');
                    if (mapDot) mapDot.className = `hud-dot ${espOnline ? 'hud-dot-green' : 'hud-dot-amber'}`;
                    if (mapTxt) mapTxt.textContent = espOnline ? 'ТЕЛЕМЕТРІЯ · LIVE' : 'ТЕЛЕМЕТРІЯ · ОФЛАЙН';

                    const mobEspDot = document.getElementById('mobEspDot');
                    if (mobEspDot) mobEspDot.className = `hud-dot ${espOnline ? 'hud-dot-green' : 'hud-dot-amber'}`;
                    setEl('mobEspPillText', espOnline ? 'ESP32: онлайн' : 'ESP32: офлайн');
                    setEl('mobBlePillText', `BLE · ${bleOnlineCnt}/2`);
                    setEl('mobRfPillText', `CC1101 · ${rfMode}`);
                    setEl('ovLiveSyncText', `Оновлено · ${new Date().toLocaleTimeString('uk-UA', { hour: '2-digit', minute: '2-digit', second: '2-digit' })}`);

                    // Overview Lighting Toggles State Sync (real tracked RF zones from server)
                    const zStates = s.zones || {};
                    const syncToggle = (btnId, subId, isOn, idleSub) => {
                        const btn = document.getElementById(btnId);
                        const sub = document.getElementById(subId);
                        if (btn) {
                            btn.classList.toggle('is-on', Boolean(isOn));
                            btn.setAttribute('aria-checked', isOn ? 'true' : 'false');
                            const row = btn.closest('.lighting-row');
                            if (row) row.classList.toggle('is-on', Boolean(isOn));
                        }
                        if (sub) {
                            sub.textContent = isOn ? 'Увімкнено' : idleSub;
                        }
                    };
                    syncToggle('ovToggleBasement', 'ovStatusBasement', Boolean(zStates.basement_light), 'Вимкнено');
                    syncToggle('ovToggleFan', 'ovStatusFan', Boolean(zStates.basement_fan), 'Вимкнено');
                    syncToggle('ovToggleKitchen', 'ovStatusKitchen', Boolean(zStates.floor2_kitchen), 'Вимкнено');
                    syncToggle('ovToggleLivingRoom', 'ovStatusLivingRoom', Boolean(zStates.floor2_living_room), 'Вимкнено');

                    // Presence & Events bottom strip (#presenceCard)
                    const pres = s.presence || {};
                    const presList = Array.isArray(pres.present_now) ? pres.present_now : [];
                    const presCnt = typeof pres.present_count === 'number' ? pres.present_count : presList.length;
                    const ovPresEl = document.getElementById('ovPresenceSummary');
                    if (ovPresEl) {
                        if (presCnt > 0) {
                            const names = presList.map(p => escapeHtml(p.name || 'Пристрій')).slice(0, 3).join(', ');
                            ovPresEl.innerHTML = `<strong>Присутність</strong> — ${presCnt} (${names})`;
                        } else {
                            ovPresEl.innerHTML = '<strong>Присутність</strong> — нікого не зафіксовано';
                        }
                    }
                    const ovEventsEl = document.getElementById('ovEventsText');
                    if (ovEventsEl) {
                        const espTxt = espOnline ? 'ESP32 на зв\'язку' : 'ESP32 офлайн';
                        ovEventsEl.innerHTML = `<strong>CC1101</strong> · ${escapeHtml(rfMode)} &nbsp;|&nbsp; <strong>BLE</strong> · ${bleOnlineCnt}/2 онлайн &nbsp;|&nbsp; <strong>Вузол</strong> · ${espTxt}`;
                    }

                    // Battery (calculate only from real configured sensors)
                    if (telBat) {
                        const bats = [];
                        if (fb && fb.installed !== false && fb.battery !== null && fb.battery !== undefined) bats.push(fb.battery);
                        if (f2 && f2.installed !== false && f2.battery !== null && f2.battery !== undefined) bats.push(f2.battery);
                        if (bats.length > 0) {
                            telBat.textContent = `🔋 ${Math.min(...bats)}%`;
                            telBat.title = `Заряд батарей: Підвал: ${fb.battery || '--'}%, 2-й поверх: ${f2.battery || '--'}%`;
                        } else {
                            telBat.textContent = `🔋 -- %`;
                            telBat.title = `Немає активних датчиків`;
                        }
                    }
                    updateSpeakerStatus();
                    updateProjectorStatus();
                    renderInverterStatus(s.inverter);
                }
            })
            .catch(() => {});
    }

    // --- TELEMETRY CHART (Chart.js) ---
    let activeChartFloor = 'all';
    const chartFloorBtns = document.querySelectorAll('.chart-floor-btn');
    chartFloorBtns.forEach(btn => {
        btn.addEventListener('click', () => {
            const floor = btn.getAttribute('data-chart-floor') || 'all';
            if (floor === activeChartFloor) return;
            activeChartFloor = floor;
            chartFloorBtns.forEach(b => {
                const isActive = b === btn;
                b.classList.toggle('active', isActive);
                b.setAttribute('aria-selected', isActive ? 'true' : 'false');
            });
            initOrUpdateChart();
        });
    });

    function buildChartInstance(ctx, labels, datasets, showHumidityAxis) {
        if (telemetryChart) {
            telemetryChart.data.labels = labels;
            telemetryChart.data.datasets = datasets;
            if (telemetryChart.options && telemetryChart.options.scales && telemetryChart.options.scales.y1) {
                telemetryChart.options.scales.y1.display = showHumidityAxis;
            }
            telemetryChart.update();
            return;
        }
        telemetryChart = new Chart(ctx, {
            type: 'line',
            data: {
                labels: labels,
                datasets: datasets
            },
            options: {
                responsive: true,
                maintainAspectRatio: false,
                interaction: {
                    mode: 'index',
                    intersect: false
                },
                scales: {
                    x: {
                        grid: { color: 'rgba(0, 229, 255, 0.09)' },
                        ticks: { color: '#8ecae0' }
                    },
                    y: {
                        type: 'linear',
                        display: true,
                        position: 'left',
                        grid: { color: 'rgba(0, 229, 255, 0.09)' },
                        ticks: { color: '#00e5ff' }
                    },
                    y1: {
                        type: 'linear',
                        display: showHumidityAxis,
                        position: 'right',
                        grid: { drawOnChartArea: false },
                        ticks: { color: '#ffb300' }
                    }
                },
                plugins: {
                    legend: {
                        labels: { color: '#ecfeff', font: { size: 12 } }
                    },
                    tooltip: {
                        backgroundColor: 'rgba(4, 17, 25, 0.94)',
                        titleColor: '#ecfeff',
                        bodyColor: '#8ecae0',
                        borderColor: 'rgba(0, 229, 255, 0.48)',
                        borderWidth: 1,
                        padding: 10
                    }
                }
            }
        });
    }

    function initOrUpdateChart() {
        const canvas = document.getElementById('telemetryChart');
        if (!canvas || !window.Chart) return;
        const ctx = canvas.getContext('2d');

        if (activeChartFloor === 'all') {
            Promise.all([
                fetch('/api/telemetry/history?floor=floor1&hours=24').then(r => r.json()).catch(() => ({})),
                fetch('/api/telemetry/history?floor=basement&hours=24').then(r => r.json()).catch(() => ({})),
                fetch('/api/telemetry/history?floor=floor2&hours=24').then(r => r.json()).catch(() => ({}))
            ])
                .then(([resF1, resFB, resF2]) => {
                    const seriesDefs = [
                        { label: '🏠 1-й поверх (Гараж)', color: '#00e5ff', bg: 'rgba(0, 229, 255, 0.14)', history: (resF1 && resF1.history) || [] },
                        { label: '⚓ Підвал', color: '#22c55e', bg: 'rgba(34, 197, 94, 0.14)', history: (resFB && resFB.history) || [] },
                        { label: '🏢 2-й поверх', color: '#ffb300', bg: 'rgba(255, 179, 0, 0.14)', history: (resF2 && resF2.history) || [] }
                    ];

                    const timeTsMap = new Map();
                    const floorMaps = seriesDefs.map(def => {
                        const map = new Map();
                        def.history.forEach(item => {
                            if (!item || !item.time) return;
                            const timeKey = String(item.time).slice(0, 5);
                            const tsVal = Number(item.timestamp || 0);
                            if (!timeTsMap.has(timeKey) || (tsVal > 0 && tsVal < timeTsMap.get(timeKey))) {
                                timeTsMap.set(timeKey, tsVal);
                            }
                            if (item.temperature !== null && item.temperature !== undefined) {
                                map.set(timeKey, Number(item.temperature));
                            }
                        });
                        return map;
                    });

                    const labels = Array.from(timeTsMap.entries())
                        .sort((a, b) => (a[1] && b[1]) ? (a[1] - b[1]) : a[0].localeCompare(b[0]))
                        .map(entry => entry[0]);

                    const datasets = seriesDefs.map((def, idx) => ({
                        label: def.label,
                        data: labels.map(t => floorMaps[idx].has(t) ? floorMaps[idx].get(t) : null),
                        borderColor: def.color,
                        backgroundColor: def.bg,
                        pointBackgroundColor: def.color,
                        pointBorderColor: '#030b10',
                        pointRadius: 2.5,
                        pointHoverRadius: 5,
                        borderWidth: 2.2,
                        tension: 0.35,
                        spanGaps: true,
                        fill: false,
                        yAxisID: 'y'
                    }));

                    buildChartInstance(ctx, labels, datasets, false);
                })
                .catch(err => console.warn('Chart load error:', err));
            return;
        }

        fetch(`/api/telemetry/history?floor=${encodeURIComponent(activeChartFloor)}&hours=24`)
            .then(res => res.json())
            .then(data => {
                if (data.success && data.history) {
                    const labels = data.history.map(item => item.time);
                    const temps = data.history.map(item => item.temperature);
                    const hums = data.history.map(item => item.humidity);

                    const tempGradient = ctx.createLinearGradient(0, 0, 0, 280);
                    tempGradient.addColorStop(0, 'rgba(0, 229, 255, 0.30)');
                    tempGradient.addColorStop(1, 'rgba(0, 229, 255, 0.01)');

                    const humGradient = ctx.createLinearGradient(0, 0, 0, 280);
                    humGradient.addColorStop(0, 'rgba(255, 179, 0, 0.22)');
                    humGradient.addColorStop(1, 'rgba(255, 179, 0, 0.01)');

                    const datasets = [
                        {
                            label: 'Температура (°C)',
                            data: temps,
                            borderColor: '#00e5ff',
                            backgroundColor: tempGradient,
                            pointBackgroundColor: '#38f6ff',
                            pointBorderColor: '#030b10',
                            pointHoverRadius: 5,
                            borderWidth: 2.2,
                            tension: 0.35,
                            spanGaps: true,
                            fill: true,
                            yAxisID: 'y'
                        },
                        {
                            label: 'Вологість (%)',
                            data: hums,
                            borderColor: '#ffb300',
                            backgroundColor: humGradient,
                            pointBackgroundColor: '#ffd54f',
                            pointBorderColor: '#030b10',
                            pointHoverRadius: 5,
                            borderWidth: 2,
                            tension: 0.35,
                            spanGaps: true,
                            fill: true,
                            yAxisID: 'y1'
                        }
                    ];
                    buildChartInstance(ctx, labels, datasets, true);
                }
            })
            .catch(err => console.warn('Chart load error:', err));
    }

    if (refreshChartBtn) {
        refreshChartBtn.addEventListener('click', initOrUpdateChart);
    }

    // --- MEDIA HUB & PROJECTOR CONTROLS ---
    function formatAppTime(secs) {
        if (!secs || isNaN(secs) || secs < 0) return '00:00';
        const m = Math.floor(secs / 60);
        const s = Math.floor(secs % 60);
        return `${String(m).padStart(2, '0')}:${String(s).padStart(2, '0')}`;
    }

    function updateSpeakerStatus() {
        fetch('/api/speaker/status')
            .then(res => res.json())
            .then(data => {
                if (data.success && data.speaker) {
                    const s = data.speaker;
                    const isConnected = !!s.connected;
                    const spkName = s.name || 'Bluetooth Колонка';
                    speakerIsConnected = isConnected;
                    speakerActiveName = spkName;

                    if (sidebarJblBadge) {
                        sidebarJblBadge.textContent = isConnected ? spkName : 'Відключено';
                        sidebarJblBadge.className = isConnected ? 'hud-pill hud-pill-cyan' : 'hud-pill';
                    }
                    // Sync Overview Media Now Card
                    const ovSpeakerName = document.getElementById('ovSpeakerName');
                    const ovSpeakerDot = document.getElementById('ovSpeakerDot');
                    const ovMediaTrack = document.getElementById('ovMediaTrack');
                    const ovMediaSub = document.getElementById('ovMediaSub');
                    const ovMediaPlayBtn = document.getElementById('ovMediaPlayBtn');
                    if (ovSpeakerName) {
                        ovSpeakerName.textContent = (s.floor === 'garage' || (spkName && spkName.includes('JBL'))) ? 'JBL Clip 5' : 'JX-BT';
                    }
                    if (ovSpeakerDot) {
                        ovSpeakerDot.className = `hud-dot ${isConnected ? 'hud-dot-green' : 'hud-dot-amber'}`;
                    }
                    if (ovMediaTrack) {
                        ovMediaTrack.textContent = (s.playing && s.current_track) ? s.current_track : 'Немає активного відтворення';
                    }
                    if (ovMediaSub) {
                        ovMediaSub.textContent = isConnected
                            ? `${spkName} · гучність ${s.volume ?? 33}% · радіо · проектор`
                            : 'JX-BT · JBL Clip 5 · радіо · проектор';
                    }
                    if (ovMediaPlayBtn) {
                        ovMediaPlayBtn.dataset.playing = s.playing ? 'true' : 'false';
                        ovMediaPlayBtn.innerHTML = s.playing
                            ? '<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="6" y="5" width="4" height="14" fill="currentColor"/><rect x="14" y="5" width="4" height="14" fill="currentColor"/></svg>'
                            : '<svg viewBox="0 0 24 24" aria-hidden="true"><polygon points="8 5 19 12 8 19 8 5" fill="currentColor" stroke="none"/></svg>';
                    }
                    if (window.SmartGarageHUD && typeof window.SmartGarageHUD.setEqualizerActive === 'function') {
                        window.SmartGarageHUD.setEqualizerActive(Boolean(s.playing));
                    }
                    if (jblOnlineBadge) {
                        jblOnlineBadge.textContent = isConnected ? `● ${spkName} Підключено` : `○ ${spkName} Відключено`;
                        jblOnlineBadge.style.color = isConnected ? 'var(--accent-cyan, #00f0ff)' : 'var(--text-muted, #94a3b8)';
                    }
                    if (jblStatusText) {
                        if (s.playing && s.current_track) {
                            jblStatusText.textContent = `▶ Грає на ${spkName}: ${s.current_track} (${s.volume}%)`;
                        } else {
                            jblStatusText.textContent = isConnected ? `${spkName}: Готово до відтворення (${s.volume}%)` : 'Відключено';
                        }
                    }
                    if (fullRadioStatusText) {
                        if (s.playing && s.current_track) {
                            fullRadioStatusText.textContent = `Трансляція на ${spkName}: ▶ ${s.current_track}`;
                        } else {
                            fullRadioStatusText.textContent = `Трансляція інтернет-радіо на ${spkName}`;
                        }
                    }
                    if (jblConnectBtn) {
                        jblConnectBtn.textContent = isConnected ? '🔌 Відключити' : '🔗 Підключити';
                    }
                    const fullJblNowPlaying = document.getElementById('fullJblNowPlaying');
                    const fullJblVolumeSlider = document.getElementById('fullJblVolumeSlider');
                    const fullJblVolumeVal = document.getElementById('fullJblVolumeVal');
                    const fullSpeakerBtnJxbt = document.getElementById('fullSpeakerBtnJxbt');
                    const fullSpeakerBtnJbl = document.getElementById('fullSpeakerBtnJbl');
                    const fullJblUpcomingContainer = document.getElementById('fullJblUpcomingContainer');
                    const fullJblUpcomingTrack = document.getElementById('fullJblUpcomingTrack');
                    const mediaTimelineSlider = document.getElementById('mediaTimelineSlider');
                    const mediaProgressBar = document.getElementById('mediaProgressBar');
                    const mediaTimeElapsed = document.getElementById('mediaTimeElapsed');
                    const mediaTimeDuration = document.getElementById('mediaTimeDuration');

                    if (fullJblNowPlaying) {
                        if (s.playing && s.current_track) {
                            fullJblNowPlaying.textContent = s.current_track;
                        } else {
                            fullJblNowPlaying.textContent = isConnected ? 'Готово до відтворення' : 'Відключено';
                        }
                    }
                    if (fullJblUpcomingContainer && fullJblUpcomingTrack) {
                        const upcoming = s.upcoming_track;
                        if (upcoming && upcoming.title && s.playing) {
                            const uploaderStr = upcoming.uploader ? ` • ${upcoming.uploader}` : '';
                            fullJblUpcomingContainer.style.display = 'inline-flex';
                            fullJblUpcomingTrack.textContent = `${upcoming.title}${uploaderStr}`;
                            fullJblUpcomingTrack.title = `Наступна: ${upcoming.title}${uploaderStr}`;
                        } else {
                            fullJblUpcomingContainer.style.display = 'none';
                        }
                    }
                    const dur = Number(s.duration_seconds || 0);
                    const elap = Number(s.elapsed_seconds || 0);
                    if (mediaTimeDuration) {
                        mediaTimeDuration.textContent = dur > 0 ? formatAppTime(dur) : '--:--';
                    }
                    if (mediaTimelineSlider && !isAppScrubbing) {
                        if (s.playing && dur > 0) {
                            const pct = Math.min(100, Math.max(0, (elap / dur) * 100));
                            mediaTimelineSlider.max = dur;
                            mediaTimelineSlider.value = elap;
                            mediaTimelineSlider.disabled = false;
                            if (mediaProgressBar) mediaProgressBar.style.width = `${pct}%`;
                            if (mediaTimeElapsed) mediaTimeElapsed.textContent = formatAppTime(elap);
                        } else if (s.playing) {
                            mediaTimelineSlider.value = 0;
                            mediaTimelineSlider.disabled = true;
                            if (mediaProgressBar) mediaProgressBar.style.width = '0%';
                            if (mediaTimeElapsed) mediaTimeElapsed.textContent = formatAppTime(elap);
                        } else {
                            mediaTimelineSlider.value = 0;
                            mediaTimelineSlider.disabled = true;
                            if (mediaProgressBar) mediaProgressBar.style.width = '0%';
                            if (mediaTimeElapsed) mediaTimeElapsed.textContent = '00:00';
                        }
                    }
                    if (fullJblVolumeSlider && s.volume !== undefined) {
                        fullJblVolumeSlider.value = s.volume;
                    }
                    if (fullJblVolumeVal && s.volume !== undefined) {
                        fullJblVolumeVal.textContent = s.volume + '%';
                    }
                    if (Array.isArray(s.speakers)) {
                        const sFloor1 = s.speakers.find(sp => sp.floor === 'floor1' || (sp.name && sp.name.includes('JX-BT')));
                        const sGarage = s.speakers.find(sp => sp.floor === 'garage' || (sp.name && sp.name.includes('JBL')));
                        if (fullSpeakerBtnJxbt && sFloor1 && sFloor1.mac) {
                            fullSpeakerBtnJxbt.setAttribute('data-mac', sFloor1.mac);
                        }
                        if (fullSpeakerBtnJbl && sGarage && sGarage.mac) {
                            fullSpeakerBtnJbl.setAttribute('data-mac', sGarage.mac);
                        }
                    }
                    if (fullSpeakerBtnJxbt && fullSpeakerBtnJbl) {
                        const isFloor1 = s.floor === 'floor1' || (!s.floor && s.name && s.name.includes('JX-BT'));
                        const isGarage = s.floor === 'garage' || (!s.floor && s.name && s.name.includes('JBL'));
                        if (isFloor1) {
                            fullSpeakerBtnJxbt.classList.add('active');
                            fullSpeakerBtnJbl.classList.remove('active');
                        } else if (isGarage) {
                            fullSpeakerBtnJbl.classList.add('active');
                            fullSpeakerBtnJxbt.classList.remove('active');
                        }
                    }
                }
            })
            .catch(() => {});
    }

    if (jblConnectBtn) {
        jblConnectBtn.addEventListener('click', () => {
            const endpoint = speakerIsConnected ? '/api/speaker/disconnect' : '/api/speaker/connect';
            jblConnectBtn.textContent = 'Зачекайте...';
            fetch(endpoint, { method: 'POST' })
                .then(res => res.json())
                .then(data => {
                    appendEntry('system', data.response || data.error || 'Команду виконано');
                    updateSpeakerStatus();
                })
                .catch(err => {
                    appendEntry('system', `Помилка: ${err.message}`);
                    updateSpeakerStatus();
                });
        });
    }

    const jblPrevBtn = document.getElementById('jblPrevBtn');
    if (jblPrevBtn) {
        jblPrevBtn.addEventListener('click', () => {
            fetch('/api/ytmusic/prev', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({})
            })
            .then(res => res.json())
            .then(data => {
                appendEntry('system', data.response || data.error || 'Попередній трек');
                updateSpeakerStatus();
            })
            .catch(err => appendEntry('system', `Помилка перемикання треку: ${err.message}`));
        });
    }

    const jblRewind10Btn = document.getElementById('jblRewind10Btn');
    if (jblRewind10Btn) {
        jblRewind10Btn.addEventListener('click', () => {
            fetch('/api/speaker/seek', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ delta: -10 })
            })
            .then(res => res.json())
            .then(data => {
                if (!data.success && (data.error || data.response)) {
                    appendEntry('system', `⚠️ ${data.error || data.response}`);
                }
                updateSpeakerStatus();
            })
            .catch(err => appendEntry('system', `Помилка перемотування: ${err.message}`));
        });
    }

    const jblForward10Btn = document.getElementById('jblForward10Btn');
    if (jblForward10Btn) {
        jblForward10Btn.addEventListener('click', () => {
            fetch('/api/speaker/seek', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ delta: 10 })
            })
            .then(res => res.json())
            .then(data => {
                if (!data.success && (data.error || data.response)) {
                    appendEntry('system', `⚠️ ${data.error || data.response}`);
                }
                updateSpeakerStatus();
            })
            .catch(err => appendEntry('system', `Помилка перемотування: ${err.message}`));
        });
    }

    const mediaTimelineSlider = document.getElementById('mediaTimelineSlider');
    const mediaProgressBar = document.getElementById('mediaProgressBar');
    const mediaTimeElapsed = document.getElementById('mediaTimeElapsed');
    if (mediaTimelineSlider) {
        mediaTimelineSlider.addEventListener('input', () => {
            isAppScrubbing = true;
            const targetSec = parseInt(mediaTimelineSlider.value, 10) || 0;
            const maxSec = parseInt(mediaTimelineSlider.max, 10) || 100;
            if (mediaTimeElapsed) mediaTimeElapsed.textContent = formatAppTime(targetSec);
            if (mediaProgressBar && maxSec > 0) {
                mediaProgressBar.style.width = `${Math.min(100, Math.max(0, (targetSec / maxSec) * 100))}%`;
            }
        });
        const commitAppSeek = () => {
            if (!isAppScrubbing) return;
            const targetSec = parseInt(mediaTimelineSlider.value, 10) || 0;
            fetch('/api/speaker/seek', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ position: targetSec })
            })
            .then(res => res.json())
            .catch(() => {})
            .finally(() => {
                setTimeout(() => {
                    isAppScrubbing = false;
                    updateSpeakerStatus();
                }, 300);
            });
        };
        mediaTimelineSlider.addEventListener('change', commitAppSeek);
        mediaTimelineSlider.addEventListener('mouseup', commitAppSeek);
        mediaTimelineSlider.addEventListener('touchend', commitAppSeek);
    }

    const jblNextBtn = document.getElementById('jblNextBtn');
    if (jblNextBtn) {
        jblNextBtn.addEventListener('click', () => {
            fetch('/api/ytmusic/next', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({})
            })
            .then(res => res.json())
            .then(data => {
                appendEntry('system', data.response || data.error || 'Наступний трек');
                updateSpeakerStatus();
            })
            .catch(err => appendEntry('system', `Помилка перемикання треку: ${err.message}`));
        });
    }

    const fullSpeakerBtnJxbt = document.getElementById('fullSpeakerBtnJxbt');
    const fullSpeakerBtnJbl = document.getElementById('fullSpeakerBtnJbl');
    function switchFullSpeaker(target, name) {
        appendEntry('system', `Перемикання аудіо на ${name}...`);
        const payload = (typeof target === 'string' && target.includes(':'))
            ? { mac: target }
            : { floor: target, mac: target };
        fetch('/api/speaker/switch', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(payload)
        })
        .then(res => res.json())
        .then(data => {
            appendEntry('system', data.response || data.error || `Активна колонка: ${name}`);
            updateSpeakerStatus();
        })
        .catch(err => appendEntry('system', `Помилка перемикання: ${err.message}`));
    }
    if (fullSpeakerBtnJxbt) {
        fullSpeakerBtnJxbt.addEventListener('click', () => {
            const target = fullSpeakerBtnJxbt.getAttribute('data-mac') || fullSpeakerBtnJxbt.getAttribute('data-floor') || 'floor1';
            switchFullSpeaker(target, 'JX-BT (1-й поверх)');
        });
    }
    if (fullSpeakerBtnJbl) {
        fullSpeakerBtnJbl.addEventListener('click', () => {
            const target = fullSpeakerBtnJbl.getAttribute('data-mac') || fullSpeakerBtnJbl.getAttribute('data-floor') || 'garage';
            switchFullSpeaker(target, 'JBL Clip 5 (Гараж)');
        });
    }

    const fullJblVolumeSlider = document.getElementById('fullJblVolumeSlider');
    const fullJblVolumeVal = document.getElementById('fullJblVolumeVal');
    if (fullJblVolumeSlider) {
        fullJblVolumeSlider.addEventListener('input', () => {
            if (fullJblVolumeVal) fullJblVolumeVal.textContent = fullJblVolumeSlider.value + '%';
        });
        fullJblVolumeSlider.addEventListener('change', () => {
            const val = parseInt(fullJblVolumeSlider.value, 10);
            fetch('/api/speaker/volume', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ volume: val })
            })
            .then(res => res.json())
            .then(data => {
                if (!data.success && (data.error || data.response)) {
                    appendEntry('system', `⚠️ ${data.error || data.response}`);
                }
                updateSpeakerStatus();
            })
            .catch(() => updateSpeakerStatus());
        });
    }

    if (jblPauseBtn) jblPauseBtn.addEventListener('click', () => {
        fetch('/api/speaker/control', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ action: 'pause' })
        })
        .then(res => res.json())
        .then(data => {
            if (!data.success && (data.error || data.response)) {
                appendEntry('system', `⚠️ ${data.error || data.response}`);
            }
            updateSpeakerStatus();
        })
        .catch(() => updateSpeakerStatus());
    });

    if (jblResumeBtn) jblResumeBtn.addEventListener('click', () => {
        fetch('/api/speaker/control', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ action: 'resume' })
        })
        .then(res => res.json())
        .then(data => {
            if (!data.success && (data.error || data.response)) {
                appendEntry('system', `⚠️ ${data.error || data.response}`);
            }
            updateSpeakerStatus();
        })
        .catch(() => updateSpeakerStatus());
    });

    if (jblStopBtn) jblStopBtn.addEventListener('click', () => {
        fetch('/api/speaker/control', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ action: 'stop' })
        })
        .then(res => res.json())
        .then(data => {
            if (!data.success && (data.error || data.response)) {
                appendEntry('system', `⚠️ ${data.error || data.response}`);
            }
            updateSpeakerStatus();
        })
        .catch(() => updateSpeakerStatus());
    });

    function updateProjectorStatus() {
        fetch('/api/projector/status')
            .then(res => res.json())
            .then(data => {
                if (data.success && data.projector) {
                    const p = data.projector;
                    const isOnline = p.online;
                    if (sidebarProjBadge) {
                        sidebarProjBadge.textContent = isOnline ? 'Онлайн' : 'Офлайн';
                        sidebarProjBadge.className = isOnline ? 'badge badge-accent' : 'badge';
                    }
                    if (projOnlineBadge) {
                        projOnlineBadge.textContent = isOnline ? '● HY350MAX Онлайн' : '○ HY350MAX Офлайн';
                        projOnlineBadge.style.color = isOnline ? 'var(--success)' : 'var(--danger)';
                    }
                    if (projIpText) {
                        projIpText.textContent = `IP: ${p.ip || '--'}`;
                    }
                    if (projMirrorBtn) {
                        projMirrorBtn.textContent = p.mirroring ? '⏹ Зупинити трансляцію' : '🖥️ Трансляція екрану';
                    }
                }
            })
            .catch(() => {});
    }


    function loadMediaList() {
        if (!mediaGrid) return;
        fetch('/api/media/list')
            .then(res => res.json())
            .then(data => {
                if (data.success && data.media) {
                    rawMediaList = data.media;
                    renderMediaGrid();
                }
            })
            .catch(() => {
                if (mediaGrid) {
                    mediaGrid.innerHTML = '<div class="media-placeholder">Помилка завантаження медіафайлів</div>';
                }
            });
    }

    function renderMediaGrid() {
        if (!mediaGrid) return;
        const filtered = rawMediaList.filter(file => {
            if (currentMediaFilter === 'files') return !file.is_stream;
            if (currentMediaFilter === 'streams') return file.is_stream;
            return true;
        });

        if (filtered.length === 0) {
            mediaGrid.innerHTML = '<div class="media-placeholder">У цьому розділі немає відеофайлів</div>';
            return;
        }

        mediaGrid.innerHTML = '';
        filtered.forEach(file => {
            const card = document.createElement('div');
            card.className = 'media-card';
            const badgeHtml = file.is_stream
                ? '<span class="media-badge media-badge-stream">Стрім</span>'
                : '<span class="media-badge media-badge-file">Файл</span>';
            const icon = file.is_stream ? '⚡' : '🎬';

            card.innerHTML = `
                <div class="media-card-top">
                    <div class="media-card-icon">${icon}</div>
                    <div class="media-card-info">
                        <div style="display: flex; align-items: center; justify-content: space-between; gap: 6px;">
                            <div class="media-card-title" title="${file.title}">${file.title}</div>
                            ${badgeHtml}
                        </div>
                        <div class="media-card-meta">${file.size_mb} MB • ${file.modified}</div>
                    </div>
                </div>
                <div style="display: flex; gap: 6px; margin-top: 4px;">
                    <button class="media-card-btn" data-filename="${file.filename}" style="flex: 1;">
                        <span>▶ На проектор</span>
                    </button>
                    <button class="btn-ctrl btn-danger-sm btn-delete-media" data-filename="${file.filename}" title="Видалити файл" aria-label="Видалити файл ${file.filename}" style="padding: 0 10px;">
                        <span>🗑️</span>
                    </button>

                </div>
            `;
            mediaGrid.appendChild(card);
        });

        // Attach click handlers to play buttons
        mediaGrid.querySelectorAll('.media-card-btn').forEach(btn => {
            btn.addEventListener('click', () => {
                const fname = btn.getAttribute('data-filename');
                playMedia(fname);
            });
        });

        // Attach click handlers to delete buttons
        mediaGrid.querySelectorAll('.btn-delete-media').forEach(btn => {
            btn.addEventListener('click', () => {
                const fname = btn.getAttribute('data-filename');
                if (confirm(`Видалити "${fname}"?`)) {
                    fetch('/api/media/delete', {
                        method: 'POST',
                        headers: { 'Content-Type': 'application/json' },
                        body: JSON.stringify({ filename: fname })
                    })
                    .then(res => res.json())
                    .then(data => {
                        appendEntry('system', data.response || 'Файл видалено');
                        loadMediaList();
                    })
                    .catch(err => appendEntry('system', `Помилка: ${err.message}`));
                }
            });
        });
    }

    // Media Filter Tab Buttons
    if (filterAllMediaBtn) {
        filterAllMediaBtn.addEventListener('click', () => {
            currentMediaFilter = 'all';
            document.querySelectorAll('.media-filter-tabs .btn-sm').forEach(b => b.classList.remove('active'));
            filterAllMediaBtn.classList.add('active');
            renderMediaGrid();
        });
    }

    if (filterFilesBtn) {
        filterFilesBtn.addEventListener('click', () => {
            currentMediaFilter = 'files';
            document.querySelectorAll('.media-filter-tabs .btn-sm').forEach(b => b.classList.remove('active'));
            filterFilesBtn.classList.add('active');
            renderMediaGrid();
        });
    }

    if (filterStreamsBtn) {
        filterStreamsBtn.addEventListener('click', () => {
            currentMediaFilter = 'streams';
            document.querySelectorAll('.media-filter-tabs .btn-sm').forEach(b => b.classList.remove('active'));
            filterStreamsBtn.classList.add('active');
            renderMediaGrid();
        });
    }

    if (cleanupStreamsBtn) {
        cleanupStreamsBtn.addEventListener('click', () => {
            if (confirm('Видалити всі тимчасові кешовані стріми YouTube? Постійні медіафайли залишаться.')) {
                cleanupStreamsBtn.textContent = 'Очищення...';
                fetch('/api/media/cleanup', { method: 'POST' })
                    .then(res => res.json())
                    .then(data => {
                        appendEntry('system', `🧹 ${data.response || 'Кеш стрімів очищено'}`);
                        cleanupStreamsBtn.textContent = '🧹 Очистити стріми';
                        loadMediaList();
                    })
                    .catch(err => {
                        cleanupStreamsBtn.textContent = '🧹 Очистити стріми';
                        appendEntry('system', `Помилка очищення: ${err.message}`);
                    });
            }
        });
    }

    // --- INTERNET RADIO (FULL PAGE) ---
    function loadFullRadioStations(query = '') {
        if (!fullRadioStationsContainer) return;
        fullRadioStationsContainer.innerHTML = '<div style="font-size: 12px; color: var(--text-muted); padding: 6px;">⏳ Завантаження станцій...</div>';
        const url = query ? `/api/radio/search?q=${encodeURIComponent(query)}` : '/api/radio/stations?limit=24';

        fetch(url)
            .then(res => res.json())
            .then(data => {
                if (data.success && data.stations && data.stations.length > 0) {
                    renderFullRadioStations(data.stations);
                } else {
                    fullRadioStationsContainer.innerHTML = '<div style="font-size: 12px; color: var(--text-muted); padding: 6px;">Станцій не знайдено</div>';
                }
            })
            .catch(() => {
                fullRadioStationsContainer.innerHTML = '<div style="font-size: 12px; color: #ff0055; padding: 6px;">Помилка завантаження станцій</div>';
            });
    }

    function renderFullRadioStations(stations) {
        if (!fullRadioStationsContainer) return;
        fullRadioStationsContainer.innerHTML = '';
        stations.forEach(st => {
            const chip = document.createElement('div');
            chip.className = 'radio-chip';
            if (fullActiveRadioUrl === st.url) {
                chip.classList.add('active');
            }

            const iconHtml = st.favicon
                ? `<img src="${st.favicon}" alt="" loading="lazy" onerror="this.parentElement.textContent='📻'">`
                : '📻';
            const cleanName = st.name.length > 22 ? st.name.substring(0, 20) + '...' : st.name;
            const primaryTag = st.tags ? st.tags.split(',')[0].trim() : '';

            chip.innerHTML = `
                <span class="radio-icon-box">${iconHtml}</span>
                <span title="${st.name}">${cleanName}</span>
                ${primaryTag ? `<span class="radio-tag">${primaryTag}</span>` : ''}
            `;

            chip.addEventListener('click', () => {
                fullActiveRadioUrl = st.url;
                document.querySelectorAll('#fullRadioStationsContainer .radio-chip').forEach(c => c.classList.remove('active'));
                chip.classList.add('active');

                if (fullRadioStatusText) fullRadioStatusText.textContent = `▶ Грає: ${st.name}`;
                if (jblStatusText) jblStatusText.textContent = `▶ Радіо: ${st.name}`;
                appendEntry('system', `📻 Запуск трансляції радіо "${st.name}" на ${speakerActiveName}...`);

                fetch('/api/radio/play', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ url: st.url, name: st.name })
                })
                .then(res => res.json())
                .then(data => {
                    appendEntry('system', data.response || data.error || `Трансляція ${st.name} активна`);
                    updateSpeakerStatus();
                })
                .catch(err => {
                    appendEntry('system', `Помилка трансляції радіо: ${err.message}`);
                });
            });

            fullRadioStationsContainer.appendChild(chip);
        });
    }

    if (fullBtnRadioSearch && fullRadioSearchInput) {
        fullBtnRadioSearch.addEventListener('click', () => {
            const q = fullRadioSearchInput.value.trim();
            loadFullRadioStations(q);
        });

        fullRadioSearchInput.addEventListener('keydown', (e) => {
            if (e.key === 'Enter') {
                e.preventDefault();
                const q = fullRadioSearchInput.value.trim();
                loadFullRadioStations(q);
            }
        });
    }

    if (fullBtnRadioReset) {
        fullBtnRadioReset.addEventListener('click', () => {
            if (fullRadioSearchInput) fullRadioSearchInput.value = '';
            loadFullRadioStations('');
        });
    }

    // --- MEDIA HUB SUB-TABS SWITCHER ---
    document.querySelectorAll('.media-subtab-btn').forEach(btn => {
        btn.addEventListener('click', () => {
            const targetId = btn.getAttribute('data-target');
            document.querySelectorAll('.media-subtab-btn').forEach(b => {
                b.classList.remove('active');
                b.setAttribute('aria-selected', 'false');
            });
            document.querySelectorAll('.media-subtab-pane').forEach(p => p.classList.remove('active'));
            btn.classList.add('active');
            btn.setAttribute('aria-selected', 'true');
            const targetPane = document.getElementById(targetId);
            if (targetPane) targetPane.classList.add('active');
        });
    });

    // --- YOUTUBE MUSIC CONTROLS (WEB PANEL) ---
    const ytPlaylistsContainer = document.getElementById('ytPlaylistsContainer');
    const ytPlaylistsCountBadge = document.getElementById('ytPlaylistsCountBadge');
    const ytLikedCountBadge = document.getElementById('ytLikedCountBadge');
    const ytPlaylistsSearch = document.getElementById('ytPlaylistsSearch');
    const btnYtRefreshPlaylists = document.getElementById('btnYtRefreshPlaylists');

    const btnYtPlayLiked = document.getElementById('btnYtPlayLiked');
    const btnYtShuffleLiked = document.getElementById('btnYtShuffleLiked');
    const btnYtBrowseLiked = document.getElementById('btnYtBrowseLiked');

    const ytTrackViewerCard = document.getElementById('ytTrackViewerCard');
    const ytActivePlaylistTitle = document.getElementById('ytActivePlaylistTitle');
    const ytActivePlaylistCount = document.getElementById('ytActivePlaylistCount');
    const btnYtCloseTracks = document.getElementById('btnYtCloseTracks');
    const btnYtPlayCurrentAll = document.getElementById('btnYtPlayCurrentAll');
    const btnYtShuffleCurrentAll = document.getElementById('btnYtShuffleCurrentAll');
    const ytTrackSearchInput = document.getElementById('ytTrackSearchInput');
    const ytTracksListContainer = document.getElementById('ytTracksListContainer');

    let ytPlaylistsCache = [];
    let ytActivePlaylistData = { id: 'LM', title: 'Улюблені пісні', tracks: [] };

    function loadYTMusicPlaylists(forceRefresh = false) {
        if (!ytPlaylistsContainer) return;
        ytPlaylistsContainer.innerHTML = '<div style="grid-column: 1 / -1; font-size: 13px; color: var(--text-muted); padding: 16px; text-align: center;">⏳ Оновлення списків YouTube Music...</div>';

        fetch(`/api/ytmusic/playlists?refresh=${forceRefresh ? 1 : 0}`)
            .then(res => res.json())
            .then(data => {
                if (data.success && data.playlists) {
                    ytPlaylistsCache = data.playlists;
                    // Find Liked Music count
                    const likedPl = data.playlists.find(p => p.is_liked || p.id === 'LM');
                    if (likedPl && ytLikedCountBadge) {
                        ytLikedCountBadge.textContent = `${likedPl.track_count || 116}+`;
                    }
                    if (ytPlaylistsCountBadge) {
                        const customCount = data.playlists.filter(p => !p.is_liked && p.id !== 'LM').length;
                        ytPlaylistsCountBadge.textContent = `${customCount} списків`;
                    }
                    renderYTPlaylists(ytPlaylistsCache, ytPlaylistsSearch ? ytPlaylistsSearch.value.trim() : '');
                } else {
                    ytPlaylistsContainer.innerHTML = '<div style="grid-column: 1 / -1; font-size: 13px; color: var(--text-muted); padding: 16px; text-align: center;">Плейлистів не знайдено</div>';
                }
            })
            .catch(err => {
                ytPlaylistsContainer.innerHTML = `<div style="grid-column: 1 / -1; font-size: 13px; color: #ff0055; padding: 16px; text-align: center;">Помилка завантаження: ${err.message}</div>`;
            });
    }

    function renderYTPlaylists(playlists, filterText = '') {
        if (!ytPlaylistsContainer) return;
        ytPlaylistsContainer.innerHTML = '';

        const customPlaylists = playlists.filter(p => !p.is_liked && p.id !== 'LM');
        const q = filterText.toLowerCase();
        const filtered = customPlaylists.filter(p => p.title.toLowerCase().includes(q));

        if (filtered.length === 0) {
            ytPlaylistsContainer.innerHTML = '<div style="grid-column: 1 / -1; font-size: 13px; color: var(--text-muted); padding: 16px; text-align: center;">Плейлистів за запитом не знайдено</div>';
            return;
        }

        filtered.forEach(pl => {
            const card = document.createElement('div');
            card.className = 'yt-playlist-card';

            const countText = pl.track_count ? `${pl.track_count} треків` : 'Плейлист';

            card.innerHTML = `
                <div style="display: flex; justify-content: space-between; align-items: flex-start; gap: 8px;">
                    <div class="yt-pl-title">
                        <span>🎵</span>
                        <span title="${pl.title}">${pl.title}</span>
                    </div>
                    <span class="yt-pl-count">${countText}</span>
                </div>
                <div class="yt-pl-actions">
                    <button type="button" class="btn-ctrl btn-play-pl" aria-label="Відтворити плейлист">▶ Слухати</button>
                    <button type="button" class="btn-ctrl btn-shuffle-pl" aria-label="Відтворити у випадковому порядку">🔀 Shuffle</button>
                    <button type="button" class="btn-ctrl btn-browse-pl" style="color: var(--accent-cyan); border-color: rgba(0,240,255,0.3);" aria-label="Переглянути треки плейлиста">☰ Треки</button>
                </div>
            `;

            card.querySelector('.btn-play-pl').addEventListener('click', (e) => {
                e.stopPropagation();
                playYTPlaylist(pl.id, false, pl.title);
            });

            card.querySelector('.btn-shuffle-pl').addEventListener('click', (e) => {
                e.stopPropagation();
                playYTPlaylist(pl.id, true, pl.title);
            });

            card.querySelector('.btn-browse-pl').addEventListener('click', (e) => {
                e.stopPropagation();
                openYTPlaylistTracks(pl.id, pl.title);
            });

            card.addEventListener('click', () => {
                openYTPlaylistTracks(pl.id, pl.title);
            });

            ytPlaylistsContainer.appendChild(card);
        });
    }

    function playYTPlaylist(playlistId, shuffle = false, playlistTitle = '') {
        const title = playlistTitle || (playlistId === 'LM' ? 'Улюблені пісні' : 'Плейлист');
        appendEntry('system', `🎵 Запуск ${shuffle ? 'випадкового порядку ' : ''}з '${title}' на ${speakerActiveName}...`);

        fetch('/api/ytmusic/play', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                playlist_id: playlistId,
                shuffle: shuffle
            })
        })
        .then(res => res.json())
        .then(data => {
            appendEntry('system', data.response || data.error || `Відтворення '${title}' запущено`);
            updateSpeakerStatus();
        })
        .catch(err => {
            appendEntry('system', `Помилка запуску плейлиста: ${err.message}`);
        });
    }

    function openYTPlaylistTracks(playlistId, playlistTitle) {
        if (!ytTrackViewerCard || !ytTracksListContainer) return;

        ytActivePlaylistData.id = playlistId;
        ytActivePlaylistData.title = playlistTitle;
        ytActivePlaylistData.tracks = [];

        ytTrackViewerCard.style.display = 'block';
        if (ytActivePlaylistTitle) ytActivePlaylistTitle.textContent = playlistTitle;
        if (ytActivePlaylistCount) ytActivePlaylistCount.textContent = 'Завантаження пісень...';
        ytTracksListContainer.innerHTML = '<div style="font-size: 12px; color: var(--text-muted); padding: 14px; text-align: center;">⏳ Отримання списку пісень...</div>';

        ytTrackViewerCard.scrollIntoView({ behavior: 'smooth', block: 'nearest' });

        fetch(`/api/ytmusic/playlist/${playlistId}/tracks`)
            .then(res => res.json())
            .then(data => {
                if (data.success && data.tracks && data.tracks.length > 0) {
                    ytActivePlaylistData.tracks = data.tracks;
                    if (ytActivePlaylistCount) ytActivePlaylistCount.textContent = `${data.tracks.length} пісень`;
                    renderYTTracks(data.tracks);
                } else {
                    ytTracksListContainer.innerHTML = '<div style="font-size: 12px; color: var(--text-muted); padding: 14px; text-align: center;">Не знайдено пісень у цьому плейлисті</div>';
                    if (ytActivePlaylistCount) ytActivePlaylistCount.textContent = '0 пісень';
                }
            })
            .catch(err => {
                ytTracksListContainer.innerHTML = `<div style="font-size: 12px; color: #ff0055; padding: 14px; text-align: center;">Помилка завантаження пісень: ${err.message}</div>`;
            });
    }

    function formatDuration(sec) {
        if (!sec || isNaN(sec)) return '';
        const m = Math.floor(sec / 60);
        const s = Math.floor(sec % 60);
        return `${m}:${s < 10 ? '0' : ''}${s}`;
    }

    function renderYTTracks(tracks, filterText = '') {
        if (!ytTracksListContainer) return;
        ytTracksListContainer.innerHTML = '';

        const q = filterText.toLowerCase();
        const filtered = tracks.filter(t => 
            t.title.toLowerCase().includes(q) || 
            (t.uploader && t.uploader.toLowerCase().includes(q))
        );

        if (filtered.length === 0) {
            ytTracksListContainer.innerHTML = '<div style="font-size: 12px; color: var(--text-muted); padding: 12px; text-align: center;">Пісень за запитом не знайдено</div>';
            return;
        }

        filtered.forEach((tr, index) => {
            const row = document.createElement('div');
            row.className = 'yt-track-row';

            const durStr = formatDuration(tr.duration);

            row.innerHTML = `
                <div class="yt-track-main">
                    <span class="yt-track-idx">${index + 1}</span>
                    <button type="button" class="yt-track-playbtn" title="Відтворити трек" aria-label="Відтворити ${tr.title}">▶</button>
                    <div class="yt-track-meta">
                        <span class="yt-track-title" title="${tr.title}">${tr.title}</span>
                        ${tr.uploader ? `<span class="yt-track-artist">${tr.uploader}</span>` : ''}
                    </div>
                </div>
                ${durStr ? `<span class="yt-track-time">${durStr}</span>` : ''}
            `;

            row.addEventListener('click', () => {
                playYTTrack(ytActivePlaylistData.id, tr.id, tr.title, tr.uploader);
                document.querySelectorAll('.yt-track-row').forEach(r => r.classList.remove('playing'));
                row.classList.add('playing');
            });

            ytTracksListContainer.appendChild(row);
        });
    }

    function playYTTrack(playlistId, trackId, trackTitle, uploader) {
        appendEntry('system', `▶ Запуск треку '${trackTitle}' на ${speakerActiveName}...`);

        fetch('/api/ytmusic/play', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                playlist_id: playlistId,
                track_id: trackId,
                track_title: trackTitle,
                uploader: uploader,
                shuffle: false
            })
        })
        .then(res => res.json())
        .then(data => {
            appendEntry('system', data.response || data.error || `Грає: ${trackTitle}`);
            updateSpeakerStatus();
        })
        .catch(err => {
            appendEntry('system', `Помилка запуску треку: ${err.message}`);
        });
    }

    if (btnYtPlayLiked) {
        btnYtPlayLiked.addEventListener('click', () => {
            playYTPlaylist('LM', false, 'Улюблені пісні');
        });
    }

    if (btnYtShuffleLiked) {
        btnYtShuffleLiked.addEventListener('click', () => {
            playYTPlaylist('LM', true, 'Улюблені пісні');
        });
    }

    if (btnYtBrowseLiked) {
        btnYtBrowseLiked.addEventListener('click', () => {
            openYTPlaylistTracks('LM', 'Улюблені пісні (Liked Music)');
        });
    }

    if (btnYtRefreshPlaylists) {
        btnYtRefreshPlaylists.addEventListener('click', () => {
            loadYTMusicPlaylists(true);
        });
    }

    if (ytPlaylistsSearch) {
        ytPlaylistsSearch.addEventListener('input', () => {
            renderYTPlaylists(ytPlaylistsCache, ytPlaylistsSearch.value.trim());
        });
    }

    if (btnYtCloseTracks && ytTrackViewerCard) {
        btnYtCloseTracks.addEventListener('click', () => {
            ytTrackViewerCard.style.display = 'none';
        });
    }

    if (btnYtPlayCurrentAll) {
        btnYtPlayCurrentAll.addEventListener('click', () => {
            playYTPlaylist(ytActivePlaylistData.id, false, ytActivePlaylistData.title);
        });
    }

    if (btnYtShuffleCurrentAll) {
        btnYtShuffleCurrentAll.addEventListener('click', () => {
            playYTPlaylist(ytActivePlaylistData.id, true, ytActivePlaylistData.title);
        });
    }

    if (ytTrackSearchInput) {
        ytTrackSearchInput.addEventListener('input', () => {
            renderYTTracks(ytActivePlaylistData.tracks, ytTrackSearchInput.value.trim());
        });
    }

    function playMedia(filename) {
        appendEntry('system', `Запуск відтворення: ${filename} на проекторі...`);
        fetch('/api/media/play', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ filename: filename })
        })
        .then(res => res.json())
        .then(data => {
            appendEntry('system', data.response || (data.success ? 'Відтворення запущено' : 'Помилка відтворення'));
        })
        .catch(err => appendEntry('system', `Помилка: ${err.message}`));
    }

    function controlProjector(action, value) {
        fetch('/api/media/control', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ action: action, value: value })
        })
        .then(res => res.json())
        .then(data => {
            appendEntry('system', data.response || 'Команду проектору виконано');
        })
        .catch(err => appendEntry('system', `Помилка: ${err.message}`));
    }

    if (projPauseBtn) projPauseBtn.addEventListener('click', () => controlProjector('pause'));
    if (projResumeBtn) projResumeBtn.addEventListener('click', () => controlProjector('resume'));
    if (projStopBtn) projStopBtn.addEventListener('click', () => controlProjector('stop'));
    if (projMirrorBtn) {
        projMirrorBtn.addEventListener('click', () => {
            fetch('/api/projector/mirror', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ action: 'toggle' })
            })
            .then(res => res.json())
            .then(data => {
                updateProjectorStatus();
                appendEntry('system', data.mirroring ? 'Трансляцію екрану запущено' : 'Трансляцію екрану зупинено');
            });
        });
    }

    if (refreshMediaBtn) refreshMediaBtn.addEventListener('click', loadMediaList);

    if (streamForm) {
        streamForm.addEventListener('submit', (e) => {
            e.preventDefault();
            const query = (streamInput ? streamInput.value : '').trim();
            if (!query) return;

            appendEntry('user', `Стрім на проектор: ${query}`);
            appendEntry('system', `Завантаження та запуск потоку для "${query}"...`);
            setLoading(true);

            fetch('/api/media/stream_url', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ query: query })
            })
            .then(res => res.json())
            .then(data => {
                appendEntry('ai', data.response || 'Стрім запущено на проекторі');
                if (streamInput) streamInput.value = '';
                loadMediaList();
            })
            .catch(err => appendEntry('system', `Помилка стрімінгу: ${err.message}`))
            .finally(() => setLoading(false));
        });
    }

    // --- TIMERS & INITIAL CALLS ---
    checkHealth();
    updateTelemetry();
    updateProjectorStatus();
    loadFullRadioStations();
    loadMediaList();
    setInterval(checkHealth, 15000);
    setInterval(updateTelemetry, 4000);
    setInterval(updateProjectorStatus, 20000);
    setInterval(() => {
        if (sessionStorage.getItem('sg_admin_auth') === 'true' && document.getElementById('adminTab')?.classList.contains('active')) {
            loadPresenceData();
            loadRfStatus();
        }
    }, 5000);
    // Auto-update climate chart every 30 minutes (1800000 ms)
    setInterval(() => {
        if (document.getElementById('chartsTab')?.classList.contains('active')) {
            initOrUpdateChart();
        }
    }, 1800000);

    // --- FORMAT TIME ---
    function getCurrentTime() {
        return new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
    }

    // --- TEXT TO SPEECH (TTS) ---
    function cleanSpeechText(text) {
        if (!text) return '';
        let clean = text
            .replace(/https?:\/\/\S+/g, '')
            .replace(/\p{Extended_Pictographic}/gu, '')
            .replace(/[\u{1F300}-\u{1FAFF}\u{2600}-\u{27BF}\u{FE00}-\u{FE0F}\u{1F900}-\u{1F9FF}\u{200D}]/gu, '')
            .replace(/[*_#`~[\]()]/g, ' ')
            // Strip single and double quotes (prevents staccato robotic pauses in neural TTS)
            .replace(/['"«»“”]/g, '')
            .replace(/(\d+(?:[.,]\d+)?)\s*°C/g, '$1 градусів')
            .replace(/°C/g, ' градусів')
            .replace(/(\d+(?:[.,]\d+)?)\s*%/g, '$1 відсотків')
            .replace(/%/g, ' відсотків')
            .replace(/1-й\s*поверх/gi, 'перший поверх')
            .replace(/2-й\s*поверх/gi, 'другий поверх')
            .replace(/1-му\s*поверсі/gi, 'першому поверсі')
            .replace(/2-му\s*поверсі/gi, 'другому поверсі')
            .replace(/на\s+музика\s+(?:1-й|перший|1)\s+поверх/gi, 'на першому поверсі')
            .replace(/на\s+музика\s+1/gi, 'на першому поверсі')
            .replace(/\[онлайн\]/gi, 'онлайн')
            .replace(/\[офлайн\]/gi, 'офлайн')
            // Radio & Latin names to phonetic Ukrainian
            .replace(/\bhit\s*fm\b/gi, 'Хіт ФМ')
            .replace(/\bkiss\s*fm\b/gi, 'Кіс ФМ')
            .replace(/\blounge\s*fm\b/gi, 'Лаундж ФМ')
            .replace(/\bradio\s*roks\b/gi, 'Радіо Рокс')
            .replace(/\bradio\s*jazz\b/gi, 'Радіо Джаз')
            .replace(/\bfm\b/gi, 'ФМ')
            // Punctuation to conversational intonational pauses
            .replace(/[:;]+/g, ', ')
            .replace(/\s+[-—–]\s+/g, ', ')
            .replace(/[-—–]+/g, ' ')
            .replace(/\s+/g, ' ')
            .replace(/\s+([.,!?])/g, '$1')
            .trim();
        if (clean && !/[.!?]$/.test(clean)) {
            clean += '.';
        }
        return clean;
    }

    let cachedUkVoiceApp = null;
    function getUkrainianVoiceApp() {
        if (!('speechSynthesis' in window)) return null;
        const voices = window.speechSynthesis.getVoices() || [];
        if (!voices || voices.length === 0) return null;
        return voices.find(v => {
            const lang = (v.lang || '').toLowerCase().replace(/_/g, '-');
            const name = (v.name || '').toLowerCase();
            const isEnglish = lang.startsWith('en') || name.includes('english') || name.includes('british') || name.includes('united kingdom');
            if (isEnglish) return false;
            return lang === 'uk' || lang.startsWith('uk-') || name.includes('ukrain') || name.includes('україн');
        }) || null;
    }

    let currentTtsAudioApp = null;
    let currentTtsUrlApp = null;

    function stopTtsPlaybackApp() {
        if (currentTtsAudioApp) {
            try {
                currentTtsAudioApp.pause();
                currentTtsAudioApp.currentTime = 0;
            } catch (_) {}
            currentTtsAudioApp = null;
        }
        if (currentTtsUrlApp) {
            try { URL.revokeObjectURL(currentTtsUrlApp); } catch (_) {}
            currentTtsUrlApp = null;
        }
        if ('speechSynthesis' in window) {
            try { window.speechSynthesis.cancel(); } catch (_) {}
        }
        isSpeakingApp = false;
    }

    function playBrowserSpeechSynthesisApp(clean, onEnded) {
        if (!('speechSynthesis' in window)) {
            if (typeof onEnded === 'function') onEnded();
            return;
        }
        try {
            window.speechSynthesis.cancel();
            const utt = new SpeechSynthesisUtterance(clean);
            utt.lang = 'uk-UA';
            const ukVoice = getUkrainianVoiceApp();
            if (ukVoice) utt.voice = ukVoice;
            utt.onend = () => {
                if (typeof onEnded === 'function') onEnded();
            };
            utt.onerror = () => {
                if (typeof onEnded === 'function') onEnded();
            };
            window.speechSynthesis.speak(utt);
        } catch (e) {
            console.warn('Browser speechSynthesis error:', e);
            if (typeof onEnded === 'function') onEnded();
        }
    }

    function speakText(text, onEnded) {
        if (!ttsEnabled) {
            if (typeof onEnded === 'function') onEnded();
            return;
        }
        const clean = cleanSpeechText(text);
        if (!clean) {
            if (typeof onEnded === 'function') onEnded();
            return;
        }

        // Система починає говорити: вимикаємо розпізнавання
        isSpeakingApp = true;
        stopListening();

        if ('speechSynthesis' in window) {
            try { window.speechSynthesis.cancel(); } catch (_) {}
        }

        if (currentTtsAudioApp) {
            try {
                currentTtsAudioApp.pause();
                currentTtsAudioApp.currentTime = 0;
            } catch (_) {}
            currentTtsAudioApp = null;
        }
        if (currentTtsUrlApp) {
            try { URL.revokeObjectURL(currentTtsUrlApp); } catch (_) {}
            currentTtsUrlApp = null;
        }

        let endedCalled = false;
        const fireEnded = () => {
            if (endedCalled) return;
            endedCalled = true;
            isSpeakingApp = false;
            if (currentTtsUrlApp) {
                try { URL.revokeObjectURL(currentTtsUrlApp); } catch (_) {}
                currentTtsUrlApp = null;
            }
            currentTtsAudioApp = null;
            if (typeof onEnded === 'function') onEnded();
        };

        let lastBrowserTtsNoticeAt = window._sgLastBrowserTtsNoticeAt || 0;
        const notifyBrowserTtsFallback = () => {
            const label = ttsToggleBtn ? ttsToggleBtn.querySelector('.tts-label') : null;
            if (label) {
                label.textContent = 'Озвучення: Браузер (резерв)';
                label.title = 'Серверне озвучення недоступне — використовується браузерний speechSynthesis';
            }
            const nowTs = Date.now();
            if (nowTs - lastBrowserTtsNoticeAt > 30000) {
                lastBrowserTtsNoticeAt = nowTs;
                window._sgLastBrowserTtsNoticeAt = nowTs;
                appendEntry('system', 'Серверне озвучення недоступне — використано резервний синтез браузера (speechSynthesis).');
            }
        };

        const ttsUrl = '/api/voice/tts?text=' + encodeURIComponent(clean);
        fetch(ttsUrl)
            .then(res => {
                if (!res.ok) {
                    throw new Error(`Server TTS HTTP ${res.status}`);
                }
                const provider = res.headers.get('X-TTS-Provider') || 'server';
                const isFallback = res.headers.get('X-TTS-Fallback') === 'true';
                if (isFallback) {
                    console.info(`[TTS] Використано серверний fallback: ${provider}`);
                }
                const label = ttsToggleBtn ? ttsToggleBtn.querySelector('.tts-label') : null;
                if (label && ttsEnabled) {
                    label.textContent = 'Озвучення: Увімк';
                    label.title = '';
                }
                return res.blob();
            })
            .then(blob => {
                if (!blob || blob.size === 0) {
                    throw new Error('Отримано порожнє аудіо від сервера');
                }
                currentTtsUrlApp = URL.createObjectURL(blob);
                currentTtsAudioApp = new Audio(currentTtsUrlApp);
                currentTtsAudioApp.onended = fireEnded;
                currentTtsAudioApp.onerror = () => {
                    console.warn('Audio playback error, fallback to browser synthesis');
                    notifyBrowserTtsFallback();
                    playBrowserSpeechSynthesisApp(clean, fireEnded);
                };
                currentTtsAudioApp.play().catch(playErr => {
                    console.warn('[TTS] Autoplay blocked or playback prevented by browser:', playErr.message);
                    if ('speechSynthesis' in window) {
                        notifyBrowserTtsFallback();
                        playBrowserSpeechSynthesisApp(clean, fireEnded);
                    } else {
                        fetch('/api/voice/speak', {
                            method: 'POST',
                            headers: { 'Content-Type': 'application/json' },
                            body: JSON.stringify({ text: clean })
                        }).catch(e => console.warn('Server TTS speak_locally failed:', e));
                        setTimeout(fireEnded, Math.min(Math.max(clean.length * 80, 1800), 5000));
                    }
                });
            })
            .catch(err => {
                console.warn('[TTS] Серверний синтез недоступний:', err.message);
                if ('speechSynthesis' in window) {
                    notifyBrowserTtsFallback();
                    playBrowserSpeechSynthesisApp(clean, fireEnded);
                } else {
                    // Якщо браузер не має speechSynthesis, передаємо на Bluetooth/PipeWire сервера
                    fetch('/api/voice/speak', {
                        method: 'POST',
                        headers: { 'Content-Type': 'application/json' },
                        body: JSON.stringify({ text: clean })
                    }).catch(e => console.warn('Server TTS speak_locally failed:', e));
                    setTimeout(fireEnded, Math.min(Math.max(clean.length * 80, 1800), 5000));
                }
            });
    }

    // --- STRIP ECHO & WAKE PREFIXES ---
    const PROMPT_ECHO_REGEX_APP = /^(?:що\s*(?:тобі|вам)?\s*(?:потрібно|треба)|що\s*(?:потрібно|треба)|потрібно|треба|слухаю|я\s*слухаю)\s*[!?.]*$/i;

    function isPurePromptEchoApp(text) {
        if (!text || !text.trim()) return true;
        return PROMPT_ECHO_REGEX_APP.test(text.trim().toLowerCase());
    }

    function stripEchoAndWakePrefixApp(text) {
        if (!text || !text.trim()) return '';
        let clean = text.trim();
        clean = clean.replace(/^(?:(?:альо|ало|алло|але|оле|ольо)\s*[, -]?\s*гараж(?:у)?|гараж)\s*[,:;!?-]*\s*/i, '');
        clean = clean.replace(/^(?:що\s*(?:тобі|вам)?\s*(?:потрібно|треба)|слухаю|я\s*слухаю)\s*[,:;!?-]*\s*/i, '');
        return clean.trim();
    }

    // --- SPEECH RECOGNITION (STT) ---
    const SpeechRecognition = window.SpeechRecognition || window.webkitSpeechRecognition;

    function createRecognitionInstance() {
        if (!SpeechRecognition) return null;
        try {
            const inst = new SpeechRecognition();
            inst.continuous = false;
            inst.interimResults = false;
            inst.lang = 'uk-UA';

            inst.onstart = () => {
                if (isSpeakingApp || isProcessingApp) {
                    stopListening();
                    return;
                }
                isListening = true;
                if (voiceBtn) voiceBtn.classList.add('listening');
                if (voiceListeningBar) voiceListeningBar.style.display = 'flex';
                if (voiceHint) {
                    voiceHint.textContent = '🎙️ Слухаю... Говоріть команду';
                    voiceHint.style.color = '';
                }
            };

            inst.onresult = (event) => {
                const transcript = (event.results && event.results[0] && event.results[0][0])
                    ? event.results[0][0].transcript.trim()
                    : '';
                stopListening();
                if (transcript) {
                    if (isPurePromptEchoApp(transcript)) {
                        console.warn('🔇 [Anti-Loop App] Проігноровано луну запиту помічника:', transcript);
                        return;
                    }
                    const clean = stripEchoAndWakePrefixApp(transcript);
                    if (!clean || isPurePromptEchoApp(clean)) {
                        return;
                    }
                    if (commandInput) commandInput.value = clean;
                    if (voiceHint) {
                        voiceHint.textContent = `✅ Розпізнано: "${clean}"`;
                        voiceHint.style.color = '#10b981';
                    }
                    setTimeout(() => {
                        sendCommand(clean);
                    }, 250);
                }
            };

            inst.onerror = (event) => {
                console.warn('Speech recognition error:', event.error);
                isListening = false;
                if (voiceBtn) voiceBtn.classList.remove('listening');

                let errMsg = '⚠️ Помилка розпізнавання голосу';
                if (event.error === 'not-allowed') {
                    errMsg = '⚠️ Доступ до мікрофона заблоковано в браузері. Натисніть на значок налаштувань ліворуч від адреси сайту та дозвольте мікрофон.';
                    if (navigator.mediaDevices && navigator.mediaDevices.getUserMedia) {
                        navigator.mediaDevices.getUserMedia({ audio: true }).catch(() => {});
                    }
                } else if (event.error === 'network') {
                    errMsg = '⚠️ Збій підключення до служби розпізнавання Google Speech API. Перевірте інтернет або введіть команду текстом.';
                } else if (event.error === 'no-speech') {
                    errMsg = '🔇 Голос не розпізнано. Спробуйте ще раз, говорячи чіткіше.';
                } else if (event.error === 'audio-capture') {
                    errMsg = '⚠️ Не вдалося захопити аудіо з мікрофона. Перевірте, чи не зайнятий мікрофон іншою програмою.';
                } else {
                    errMsg = `⚠️ Помилка розпізнавання: ${event.error}`;
                }

                if (voiceHint) {
                    voiceHint.textContent = errMsg;
                    voiceHint.style.color = '#ef4444';
                }
                if (voiceListeningBar) {
                    voiceListeningBar.style.display = 'flex';
                    setTimeout(() => {
                        if (!isListening && voiceListeningBar) {
                            voiceListeningBar.style.display = 'none';
                            if (voiceHint) voiceHint.style.color = '';
                        }
                    }, 6000);
                }
                appendEntry('system', errMsg);
            };

            inst.onend = () => {
                if (isListening) {
                    stopListening();
                }
            };

            return inst;
        } catch (e) {
            console.error('Failed to create SpeechRecognition instance:', e);
            return null;
        }
    }

    if (!SpeechRecognition && voiceBtn) {
        voiceBtn.style.opacity = '0.5';
        voiceBtn.title = 'Голосовий ввід не підтримується цим браузером';
    }

    function toggleListening() {
        if (!SpeechRecognition) {
            const warn = '⚠️ Голосовий ввід Web Speech API не підтримується у цьому браузері. Рекомендовано Google Chrome або Microsoft Edge.';
            appendEntry('system', warn);
            alert(warn);
            return;
        }

        if (isSpeakingApp || isProcessingApp) {
            console.log('🔇 Мікрофон тимчасово заблоковано: система зайнята озвученням або обробкою.');
            return;
        }

        if (isListening) {
            if (recognition) {
                try { recognition.stop(); } catch (_) {}
            }
            stopListening();
            return;
        }

        // Immediate visual feedback on click
        isListening = true;
        if (voiceBtn) voiceBtn.classList.add('listening');
        if (voiceListeningBar) voiceListeningBar.style.display = 'flex';
        if (voiceHint) {
            voiceHint.textContent = '🎙️ Підключення мікрофона... Говоріть команду';
            voiceHint.style.color = '';
        }

        try {
            if (recognition) {
                try { recognition.abort(); } catch (_) {}
            }
            recognition = createRecognitionInstance();
            if (!recognition) {
                throw new Error('Не вдалося ініціалізувати компонент розпізнавання');
            }
            recognition.start();
        } catch (e) {
            console.warn('Recognition start exception:', e);
            isListening = false;
            if (voiceBtn) voiceBtn.classList.remove('listening');
            const errText = `⚠️ Не вдалося запустити мікрофон: ${e.message || e}`;
            if (voiceHint) {
                voiceHint.textContent = errText;
                voiceHint.style.color = '#ef4444';
            }
            appendEntry('system', errText);
            setTimeout(() => {
                if (!isListening && voiceListeningBar) {
                    voiceListeningBar.style.display = 'none';
                    if (voiceHint) voiceHint.style.color = '';
                }
            }, 5000);
        }
    }

    function stopListening() {
        isListening = false;
        if (voiceBtn) voiceBtn.classList.remove('listening');
        if (voiceListeningBar) voiceListeningBar.style.display = 'none';
        if (voiceHint) voiceHint.style.color = '';
    }

    if (voiceBtn) {
        voiceBtn.addEventListener('click', toggleListening);
    }

    // TTS Toggle
    if (ttsToggleBtn) {
        ttsToggleBtn.addEventListener('click', () => {
            ttsEnabled = !ttsEnabled;
            const label = ttsToggleBtn.querySelector('.tts-label');
            if (ttsEnabled) {
                ttsIcon.textContent = '🔊';
                if (label) label.textContent = 'Озвучення: Увімк';
                ttsToggleBtn.classList.remove('disabled');
            } else {
                stopTtsPlaybackApp();
                ttsIcon.textContent = '🔇';
                if (label) label.textContent = 'Озвучення: Вимк';
                ttsToggleBtn.classList.add('disabled');
            }
        });
    }

    // --- APPEND MESSAGE TO HISTORY ---
    function appendEntry(role, text) {
        if (!history) return;
        const entry = document.createElement('div');
        entry.classList.add('entry');

        const meta = document.createElement('div');
        meta.classList.add('entry-meta');

        const tag = document.createElement('span');
        tag.classList.add('sender-tag');

        const time = document.createElement('span');
        time.classList.add('time');
        time.textContent = getCurrentTime();

        if (role === 'user') {
            entry.classList.add('user-entry');
            tag.classList.add('user-tag');
            tag.textContent = 'Ви';
            meta.appendChild(time);
            meta.appendChild(tag);
        } else if (role === 'system') {
            entry.classList.add('system-entry');
            tag.classList.add('system-tag');
            tag.textContent = 'Система';
            meta.appendChild(tag);
            meta.appendChild(time);
        } else {
            entry.classList.add('ai-entry');
            tag.classList.add('ai-tag');
            tag.textContent = 'Smart Garage AI';
            meta.appendChild(tag);
            meta.appendChild(time);
        }

        const bubble = document.createElement('div');
        bubble.classList.add('entry-bubble');
        bubble.textContent = text;

        entry.appendChild(meta);
        entry.appendChild(bubble);
        history.appendChild(entry);
        history.scrollTop = history.scrollHeight;
    }

    // --- SEND COMMAND ---
    function sendCommand(cmdText) {
        if (!cmdText || isPurePromptEchoApp(cmdText)) return;
        let command = stripEchoAndWakePrefixApp(cmdText || '');
        if (!command || isPurePromptEchoApp(command)) return;

        isProcessingApp = true;
        stopListening();

        appendEntry('user', command);
        if (commandInput) {
            commandInput.value = '';
        }

        setLoading(true);

        let webSessionId = sessionStorage.getItem('sg_session_id');
        const reqPayload = { command: command };
        if (webSessionId) {
            reqPayload.session_id = webSessionId;
        }

        fetch('/command', {
            method: 'POST',
            headers: {
                'Content-Type': 'application/json'
            },
            body: JSON.stringify(reqPayload)
        })
        .then(response => {
            if (!response.ok) {
                return response.json().catch(() => ({})).then(errData => {
                    if (response.status === 403) {
                        sessionStorage.removeItem('sg_session_id');
                        if (errData && typeof errData.error === 'string' && errData.error.includes('CSRF')) {
                            sessionStorage.removeItem('sg_csrf_token');
                            sessionStorage.removeItem('sg_admin_auth');
                            window.dispatchEvent(new CustomEvent('sg:auth-required', { detail: { url: '/command' } }));
                        }
                    }
                    throw new Error(errData.response || errData.error || `HTTP Error ${response.status}`);
                });
            }
            return response.json();
        })
        .then(data => {
            if (data.session_id) {
                sessionStorage.setItem('sg_session_id', data.session_id);
            }
            if (data.success) {
                const aiResp = (data.response || '').trim();
                if (!aiResp || data.ignored) {
                    isProcessingApp = false;
                    if (data.deferred_playback) {
                        fetch('/api/speaker/trigger_pending', { method: 'POST' }).catch(() => {});
                    }
                    return;
                }
                appendEntry('ai', aiResp);
                const isFollowUpPrompt = /(?:потрібно|треба|слухаю|що\s*хочете|яка\s*команда)/i.test(aiResp);
                speakText(aiResp, () => {
                    isProcessingApp = false;
                    if (data.deferred_playback) {
                        fetch('/api/speaker/trigger_pending', { method: 'POST' }).catch(() => {});
                    }
                    if (isFollowUpPrompt && recognition) {
                        setTimeout(() => {
                            try {
                                if (!isListening && !isSpeakingApp && !isProcessingApp) {
                                    if (voiceHint) voiceHint.textContent = '🎙️ Слухаю команду... Назвіть дію';
                                    toggleListening();
                                }
                            } catch (_) {}
                        }, 750);
                    }
                });
                updateTelemetry();
            } else {
                isProcessingApp = false;
                appendEntry('system', `Помилка: ${data.response || 'Невідома помилка'}`);
            }
        })
        .catch(err => {
            isProcessingApp = false;
            appendEntry('system', `Помилка запиту: ${err.message}`);
        })
        .finally(() => {
            setLoading(false);
            if (commandInput) commandInput.focus();
        });
    }

    function setLoading(isLoading) {
        if (loadingIndicator && executeBtn) {
            if (isLoading) {
                loadingIndicator.style.display = 'flex';
                executeBtn.disabled = true;
                if (commandInput) commandInput.disabled = true;
                if (history) history.scrollTop = history.scrollHeight;
            } else {
                loadingIndicator.style.display = 'none';
                executeBtn.disabled = false;
                if (commandInput) commandInput.disabled = false;
            }
        }
    }

    // Form submission
    if (commandForm) {
        commandForm.addEventListener('submit', (e) => {
            e.preventDefault();
            sendCommand(commandInput.value);
        });
    }

    // Quick action buttons
    quickBtns.forEach(btn => {
        btn.addEventListener('click', () => {
            const cmd = btn.getAttribute('data-cmd');
            if (cmd) {
                sendCommand(cmd);
            }
        });
    });

    // Clear history
    if (clearBtn) {
        clearBtn.addEventListener('click', () => {
            history.innerHTML = `
                <div class="entry system-entry">
                    <div class="entry-meta">
                        <span class="sender-tag system-tag">Система</span>
                        <span class="time">${getCurrentTime()}</span>
                    </div>
                    <div class="entry-bubble">
                        Історію консолі очищено.
                    </div>
                </div>
            `;
        });
    }

    // =========================================================================
    // ADMIN & PRESENCE MANAGEMENT LOGIC
    // =========================================================================
    const adminAuthSection = document.getElementById('adminAuthSection');
    const adminContentSection = document.getElementById('adminContentSection');
    const adminPinForm = document.getElementById('adminPinForm');
    const adminPinInput = document.getElementById('adminPinInput');
    const adminPinError = document.getElementById('adminPinError');
    const adminLogoutBtn = document.getElementById('adminLogoutBtn');

    const presenceCardsGrid = document.getElementById('presenceCardsGrid');
    const btnRefreshPresence = document.getElementById('btnRefreshPresence');

    const btnTriggerEspScan = document.getElementById('btnTriggerEspScan');
    const scanDurationSelect = document.getElementById('scanDurationSelect');
    const scanStatusIndicator = document.getElementById('scanStatusIndicator');
    const scanStatusMsg = document.getElementById('scanStatusMsg');
    const scanResultsBody = document.getElementById('scanResultsBody');

    const addDeviceForm = document.getElementById('addDeviceForm');
    const devEditId = document.getElementById('devEditId');
    const devName = document.getElementById('devName');
    const devRole = document.getElementById('devRole');
    const devType = document.getElementById('devType');
    const devModel = document.getElementById('devModel');
    const devClassicMac = document.getElementById('devClassicMac');
    const devBleMac = document.getElementById('devBleMac');
    const devAbsenceMsg = document.getElementById('devAbsenceMsg');
    const devTelegramChatId = document.getElementById('devTelegramChatId');
    const devNotifyOwner = document.getElementById('devNotifyOwner');
    const btnCancelEdit = document.getElementById('btnCancelEdit');
    const formSectionTitle = document.getElementById('formSectionTitle');
    const btnSaveDeviceText = document.getElementById('btnSaveDeviceText');

    const statTotalGuests = document.getElementById('statTotalGuests');
    const statVisitsToday = document.getElementById('statVisitsToday');
    const statPresentNow = document.getElementById('statPresentNow');

    const devicesTableBody = document.getElementById('devicesTableBody');
    const logTableBody = document.getElementById('logTableBody');
    const btnRefreshLog = document.getElementById('btnRefreshLog');

    function checkAdminState() {
        sessionStorage.setItem('sg_admin_auth', 'true');
        if (!sessionStorage.getItem('sg_csrf_token')) {
            fetch('/api/csrf')
                .then(res => res.ok ? res.json() : null)
                .then(d => {
                    if (d && d.csrf_token) sessionStorage.setItem('sg_csrf_token', d.csrf_token);
                })
                .catch(() => {});
        }
        if (adminAuthSection) adminAuthSection.style.display = 'none';
        if (adminContentSection) adminContentSection.style.display = 'block';
        if (adminLogoutBtn) adminLogoutBtn.style.display = 'none';
        loadPresenceData();
        loadDevicesData();
        loadLogData();
        loadRfStatus();
        loadRelays();
        loadMappings();
    }

    if (adminPinForm) {
        adminPinForm.addEventListener('submit', (e) => {
            e.preventDefault();
            const pin = (adminPinInput ? adminPinInput.value : '').trim();
            if (!pin) return;

            fetch('/api/admin/verify', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ pin: pin })
            })
            .then(res => res.json())
            .then(data => {
                if (data.authenticated) {
                    sessionStorage.setItem('sg_admin_auth', 'true');
                    if (data.csrf_token) {
                        sessionStorage.setItem('sg_csrf_token', data.csrf_token);
                    }
                    checkAdminState();
                } else {
                    if (adminPinError) {
                        adminPinError.style.display = 'block';
                        adminPinError.textContent = data.error || 'Невірний PIN-код!';
                    }
                }
            })
            .catch(err => {
                if (adminPinError) {
                    adminPinError.style.display = 'block';
                    adminPinError.textContent = 'Помилка зв\'язку з сервером: ' + err.message;
                }
            });
        });
    }

    if (adminLogoutBtn) {
        adminLogoutBtn.addEventListener('click', () => {
            fetch('/api/admin/logout', { method: 'POST' }).finally(() => {
                sessionStorage.removeItem('sg_admin_auth');
                sessionStorage.removeItem('sg_csrf_token');
                checkAdminState(true);
            });
        });
    }

    function loadPresenceData() {
        if (!presenceCardsGrid) return;
        fetch('/api/presence/status')
            .then(res => res.json())
            .then(data => {
                if (!data.success || !data.presence) return;
                const p = data.presence;
                const devices = Object.values(p.devices || {});

                if (!devices.length) {
                    presenceCardsGrid.innerHTML = '<div class="admin-placeholder">Немає зареєстрованих осіб у базі.</div>';
                    return;
                }

                if (statPresentNow && p.present_count !== undefined) {
                    statPresentNow.textContent = p.present_count;
                }

                presenceCardsGrid.innerHTML = devices.map(d => {
                    const isPresent = (d.status === 'present');
                    const badgeClass = isPresent ? 'badge-present' : 'badge-away';
                    const badgeText = isPresent ? '🟢 В гаражі / Поруч' : '⚪ Відсутній';

                    let proxText = 'Невідомо';
                    if (d.proximity === 'immediate') proxText = 'Дуже близько (< 2м)';
                    else if (d.proximity === 'near') proxText = 'Поруч (2 - 6м)';
                    else if (d.proximity === 'approaching') proxText = 'На підході (> 6м)';

                    const icon = d.device_type === 'watch' ? '⌚' : (d.device_type === 'car' ? '🚗' : (d.device_type === 'tag' ? '🏷️' : '📱'));
                    const lastSeenStr = d.last_seen ? new Date(d.last_seen * 1000).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' }) : 'Ніколи';

                    let macParts = [];
                    if (d.classic_mac) {
                        macParts.push(`<div><strong>Classic MAC:</strong> <code class="badge-mac">${escapeHtml(d.classic_mac)}</code></div>`);
                    }
                    const rpaList = d.recent_ble_rpa || [];
                    if (rpaList.length > 0) {
                        const latestRpa = rpaList[rpaList.length - 1];
                        macParts.push(`<div><strong>BLE RPA/MAC:</strong> <code class="badge-mac">${escapeHtml(latestRpa)}</code></div>`);
                    }
                    if (macParts.length === 0) {
                        macParts.push(`<div><strong>MAC:</strong> <span class="text-muted">Не вказано</span></div>`);
                    }

                    let extraGuestInfo = '';
                    if (d.absence_voice_message) {
                        extraGuestInfo += `<div><strong>Фраза динаміка:</strong> <em>"${escapeHtml(d.absence_voice_message)}"</em></div>`;
                    }
                    if (d.telegram_chat_id) {
                        extraGuestInfo += `<div><strong>Telegram Chat:</strong> <code>${escapeHtml(d.telegram_chat_id)}</code></div>`;
                    }

                    return `
                        <div class="presence-card ${isPresent ? 'is-present' : ''}">
                            <div class="presence-card-top">
                                <span class="presence-card-name">${icon} ${escapeHtml(d.name)}</span>
                                <span class="presence-badge ${badgeClass}">${badgeText}</span>
                            </div>
                            <div class="presence-card-details">
                                <div><strong>Пристрій:</strong> ${escapeHtml(d.device_name || d.device_type)}</div>
                                ${macParts.join('')}
                                <div><strong>Дистанція:</strong> ${proxText} ${d.last_rssi ? `(${d.last_rssi} dBm)` : ''}</div>
                                <div><strong>Останній контакт:</strong> ${lastSeenStr}</div>
                                ${extraGuestInfo}
                            </div>
                        </div>
                    `;
                }).join('');
            })
            .catch(err => {
                presenceCardsGrid.innerHTML = `<div class="admin-placeholder" style="color: var(--danger);">Помилка завантаження: ${err.message}</div>`;
            });
    }

    function loadDevicesData() {
        if (!devicesTableBody) return;
        fetch('/api/presence/status')
            .then(res => res.json())
            .then(data => {
                if (!data.success || !data.presence) return;
                const devices = Object.values(data.presence.devices || {});

                if (!devices.length) {
                    devicesTableBody.innerHTML = '<tr><td colspan="7" class="text-muted text-center">Немає пристроїв у базі</td></tr>';
                    return;
                }

                devicesTableBody.innerHTML = devices.map(d => {
                    const roleUa = d.role === 'owner' ? '👑 Власник' : (d.role === 'family' ? '🏠 Сім\'я' : '👤 Гість');
                    const isPresent = (d.status === 'present');
                    const statusHtml = isPresent ? '<span class="badge badge-present">🟢 Присутній</span>' : '<span class="badge badge-away">⚪ Відсутній</span>';
                    const macStr = d.classic_mac || (d.recent_ble_rpa && d.recent_ble_rpa[d.recent_ble_rpa.length - 1]) || '—';

                    let absencePart = '';
                    if (d.absence_voice_message) {
                        absencePart += `<div><small title="${escapeHtml(d.absence_voice_message)}">🔊 <em>"${escapeHtml(d.absence_voice_message.length > 25 ? d.absence_voice_message.substring(0, 25) + '...' : d.absence_voice_message)}"</em></small></div>`;
                    }
                    if (d.telegram_chat_id) {
                        absencePart += `<div><small>💬 TG: <code>${escapeHtml(d.telegram_chat_id)}</code></small></div>`;
                    }
                    if (!absencePart) {
                        absencePart = '<span class="text-muted"><small>Стандартне</small></span>';
                    }

                    return `
                        <tr>
                            <td><strong>${escapeHtml(d.name)}</strong></td>
                            <td>${roleUa}</td>
                            <td>${escapeHtml(d.device_name)} (${d.device_type})</td>
                            <td><code>${escapeHtml(macStr)}</code></td>
                            <td>${absencePart}</td>
                            <td>${statusHtml}</td>
                            <td style="white-space: nowrap;">
                                <button class="btn-ctrl btn-edit-device" data-id="${escapeHtml(d.id)}" style="margin-right: 4px;">
                                    ✏️ Редагувати
                                </button>
                                ${d.role !== 'owner' ? `
                                <button class="btn-ctrl btn-danger-sm btn-delete-device" data-id="${escapeHtml(d.id)}">
                                    🗑️
                                </button>` : ''}
                            </td>
                        </tr>
                    `;
                }).join('');

                document.querySelectorAll('.btn-delete-device').forEach(btn => {
                    btn.addEventListener('click', () => {
                        const devId = btn.getAttribute('data-id');
                        if (!confirm(`Ви дійсно бажаєте видалити "${devId}" з реєстру?`)) return;
                        fetch(`/api/presence/devices/${devId}`, { method: 'DELETE' })
                            .then(res => res.json())
                            .then(() => {
                                loadDevicesData();
                                loadPresenceData();
                                loadLogData();
                            });
                    });
                });

                document.querySelectorAll('.btn-edit-device').forEach(btn => {
                    btn.addEventListener('click', () => {
                        const devId = btn.getAttribute('data-id');
                        const targetDev = devices.find(x => x.id === devId);
                        if (!targetDev) return;
                        if (devEditId) devEditId.value = targetDev.id;
                        if (devName) devName.value = targetDev.name || '';
                        if (devRole) devRole.value = targetDev.role || 'guest';
                        if (devType) devType.value = targetDev.device_type || 'phone';
                        if (devModel) devModel.value = targetDev.device_name || '';
                        if (devClassicMac) devClassicMac.value = targetDev.classic_mac || '';
                        if (devBleMac) {
                            const rpas = targetDev.recent_ble_rpa || [];
                            devBleMac.value = rpas.length ? rpas[rpas.length - 1] : '';
                        }
                        if (devAbsenceMsg) devAbsenceMsg.value = targetDev.absence_voice_message || '';
                        if (devTelegramChatId) devTelegramChatId.value = targetDev.telegram_chat_id || '';
                        if (devNotifyOwner) devNotifyOwner.checked = targetDev.notify_owner !== false;

                        if (formSectionTitle) formSectionTitle.textContent = `✏️ Редагування: ${targetDev.name}`;
                        if (btnSaveDeviceText) btnSaveDeviceText.textContent = `💾 Оновити налаштування "${targetDev.name}"`;
                        if (btnCancelEdit) btnCancelEdit.style.display = 'inline-block';
                        if (addDeviceForm) addDeviceForm.scrollIntoView({ behavior: 'smooth' });
                    });
                });
            });
    }

    function loadLogData() {
        if (!logTableBody) return;
        fetch('/api/presence/log?limit=30')
            .then(res => res.json())
            .then(data => {
                if (!data.success || !data.log) return;
                const logs = data.log;

                if (!logs.length) {
                    logTableBody.innerHTML = '<tr><td colspan="6" class="text-muted text-center">Журнал порожній</td></tr>';
                    return;
                }

                logTableBody.innerHTML = logs.map(l => {
                    let evBadge = '';
                    if (l.event === 'ARRIVED') evBadge = '<span class="badge badge-present">🟢 Прибув / Поруч</span>';
                    else if (l.event === 'DEPARTED') evBadge = '<span class="badge badge-away">🔴 Пішов / Поза зоною</span>';
                    else evBadge = `<span class="badge">${l.event}</span>`;

                    let proxUa = l.proximity === 'immediate' ? 'Дуже близько (<2м)' : (l.proximity === 'near' ? 'Поруч (2-6м)' : 'На підході');
                    if (l.rssi) proxUa += ` (${l.rssi} dBm)`;

                    return `
                        <tr>
                            <td><small>${escapeHtml(l.formatted_time)}</small></td>
                            <td>${evBadge}</td>
                            <td><strong>${escapeHtml(l.person_name)}</strong></td>
                            <td>${escapeHtml(l.device_name)}</td>
                            <td>${proxUa}</td>
                            <td><small><code>${escapeHtml(l.source)}</code></small></td>
                        </tr>
                    `;
                }).join('');
            });

        fetch('/api/presence/report')
            .then(res => res.json())
            .then(data => {
                if (!data.success || !data.report) return;
                const r = data.report;
                if (statTotalGuests) statTotalGuests.textContent = r.total_registered_guests || '0';
                if (statVisitsToday) statVisitsToday.textContent = r.visits_today_count || '0';
            })
            .catch(() => {});
    }

    if (btnRefreshPresence) btnRefreshPresence.addEventListener('click', loadPresenceData);
    if (btnRefreshLog) btnRefreshLog.addEventListener('click', loadLogData);

    if (btnTriggerEspScan) {
        btnTriggerEspScan.addEventListener('click', () => {
            const dur = scanDurationSelect ? scanDurationSelect.value : '15';
            if (scanStatusIndicator) {
                scanStatusIndicator.style.display = 'flex';
                if (scanStatusMsg) scanStatusMsg.textContent = `ESP32 активно сканує Bluetooth-ефір (${dur} сек)... Зачекайте`;
            }
            btnTriggerEspScan.disabled = true;

            fetch(`/api/presence/scan?duration=${dur}`, { method: 'POST' })
                .then(res => res.json())
                .then(data => {
                    if (scanStatusIndicator) scanStatusIndicator.style.display = 'none';
                    btnTriggerEspScan.disabled = false;

                    if (!data.success) {
                        alert('Помилка сканування: ' + (data.error || 'Невідома'));
                        return;
                    }

                    loadPresenceData();
                    loadDevicesData();
                    loadLogData();

                    const list = data.devices || [];
                    if (!list.length) {
                        if (scanResultsBody) {
                            scanResultsBody.innerHTML = '<tr><td colspan="4" class="text-muted text-center">Завершено. Нових пристроїв у радіусі дії не виявлено (всі наявні датчики та пристрої гаража вже прив\'язані).</td></tr>';
                        }
                        return;
                    }

                    if (scanResultsBody) {
                        scanResultsBody.innerHTML = list.map(d => {
                            const sourceTag = d.source ? `<span class="badge" style="font-size: 10px; margin-left: 6px;">${escapeHtml(d.source)}</span>` : '';
                            return `
                                <tr>
                                    <td><code>${escapeHtml(d.mac)}</code></td>
                                    <td><strong>${escapeHtml(d.name || '<Без імені / RPA>')}</strong>${sourceTag}</td>
                                    <td><strong style="color: ${d.rssi >= -65 ? 'var(--success)' : 'var(--text-primary)'};">${d.rssi} dBm</strong></td>
                                    <td>
                                        <button class="btn-ctrl btn-link-guest" data-mac="${escapeHtml(d.mac)}" data-name="${escapeHtml(d.name || '')}">
                                            ➕ Прив'язати до гостя
                                        </button>
                                    </td>
                                </tr>
                            `;
                        }).join('');

                        document.querySelectorAll('.btn-link-guest').forEach(b => {
                            b.addEventListener('click', () => {
                                const m = b.getAttribute('data-mac');
                                const n = b.getAttribute('data-name');
                                if (devEditId) devEditId.value = '';
                                if (btnCancelEdit) btnCancelEdit.style.display = 'none';
                                if (formSectionTitle) formSectionTitle.textContent = '➕ Додати гостя або новий пристрій';
                                if (btnSaveDeviceText) btnSaveDeviceText.textContent = '💾 Зберегти в базі присутності';
                                if (devBleMac) devBleMac.value = m;
                                if (devModel && n) devModel.value = n;
                                if (devName) {
                                    devName.value = n || '';
                                    devName.focus();
                                }
                                if (devAbsenceMsg) {
                                    devAbsenceMsg.value = `${n || 'Друже'}, Юри в гаражі немає, гуляйте собі далі...`;
                                }
                                if (addDeviceForm) addDeviceForm.scrollIntoView({ behavior: 'smooth' });
                            });
                        });
                    }
                })
                .catch(err => {
                    if (scanStatusIndicator) scanStatusIndicator.style.display = 'none';
                    btnTriggerEspScan.disabled = false;
                    alert('Помилка під час сканування: ' + err.message);
                });
        });
    }

    if (btnCancelEdit) {
        btnCancelEdit.addEventListener('click', () => {
            if (devEditId) devEditId.value = '';
            if (addDeviceForm) addDeviceForm.reset();
            if (formSectionTitle) formSectionTitle.textContent = '➕ Додати гостя або новий пристрій';
            if (btnSaveDeviceText) btnSaveDeviceText.textContent = '💾 Зберегти в базі присутності';
            btnCancelEdit.style.display = 'none';
        });
    }

    if (addDeviceForm) {
        addDeviceForm.addEventListener('submit', (e) => {
            e.preventDefault();
            const name = (devName ? devName.value : '').trim();
            if (!name) return;

            const editId = devEditId ? devEditId.value.trim() : '';
            const payload = {
                name: name,
                role: devRole ? devRole.value : 'guest',
                device_type: devType ? devType.value : 'phone',
                device_name: (devModel && devModel.value.trim()) || name,
                classic_mac: (devClassicMac && devClassicMac.value.trim()) || '',
                ble_mac: (devBleMac && devBleMac.value.trim()) || '',
                absence_voice_message: (devAbsenceMsg && devAbsenceMsg.value.trim()) || '',
                telegram_chat_id: (devTelegramChatId && devTelegramChatId.value.trim()) || '',
                notify_owner: devNotifyOwner ? devNotifyOwner.checked : true,
                auto_welcome: true
            };

            const url = editId ? `/api/presence/devices/${editId}` : '/api/presence/devices';
            const method = editId ? 'PUT' : 'POST';

            fetch(url, {
                method: method,
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify(payload)
            })
            .then(res => res.json())
            .then(data => {
                if (data.success) {
                    alert(editId ? `✅ Дані гостя "${name}" успішно оновлено!` : `✅ Гостя/пристрій "${name}" успішно зареєстровано в базі!`);
                    addDeviceForm.reset();
                    if (devEditId) devEditId.value = '';
                    if (btnCancelEdit) btnCancelEdit.style.display = 'none';
                    if (formSectionTitle) formSectionTitle.textContent = '➕ Додати гостя або новий пристрій';
                    if (btnSaveDeviceText) btnSaveDeviceText.textContent = '💾 Зберегти в базі присутності';
                    loadDevicesData();
                    loadPresenceData();
                    loadLogData();
                } else {
                    alert('Помилка збереження: ' + (data.error || 'Невідома'));
                }
            })
            .catch(err => alert('Помилка збереження: ' + err.message));
        });
    }

    // --- 433 MHz RF TRANSCEIVER & RADIO RELAYS LOGIC ---
    const btnRefreshRfActivity = document.getElementById('btnRefreshRfActivity');
    const btnRfDiag = document.getElementById('btnRfDiag');
    const statRfModuleStatus = document.getElementById('statRfModuleStatus');
    const statRfRssi = document.getElementById('statRfRssi');
    const statRfTxCount = document.getElementById('statRfTxCount');
    const statRfRxCount = document.getElementById('statRfRxCount');
    const statRfDedupCount = document.getElementById('statRfDedupCount');
    const statRfLastTx = document.getElementById('statRfLastTx');
    const statRfLastRx = document.getElementById('statRfLastRx');
    const rfActivityTableBody = document.getElementById('rfActivityTableBody');
    const btnClearRfActivity = document.getElementById('btnClearRfActivity');
    const btnClearRfCaptured = document.getElementById('btnClearRfCaptured');

    // CC1101 Detailed Diagnostics Elements
    const rfLivePulseBadge = document.getElementById('rfLivePulseBadge');
    const rfLivePulseDot = document.getElementById('rfLivePulseDot');
    const rfLivePulseText = document.getElementById('rfLivePulseText');
    const rfMarcStateBadge = document.getElementById('rfMarcStateBadge');
    const rfMarcStateText = document.getElementById('rfMarcStateText');
    const rfMarcStateDesc = document.getElementById('rfMarcStateDesc');
    const rfExactFreqText = document.getElementById('rfExactFreqText');
    const rfFreqRegsText = document.getElementById('rfFreqRegsText');
    const rfModulationText = document.getElementById('rfModulationText');
    const rfFilterText = document.getElementById('rfFilterText');
    const rfEdgeCountText = document.getElementById('rfEdgeCountText');
    const rfEdgeDeltaBadge = document.getElementById('rfEdgeDeltaBadge');
    const rfGdoLevelText = document.getElementById('rfGdoLevelText');
    const rfHwSummaryText = document.getElementById('rfHwSummaryText');
    const rfLearnStatusSummary = document.getElementById('rfLearnStatusSummary');
    const btnStartRfLearn120 = document.getElementById('btnStartRfLearn120');
    const btnStopRfLearn = document.getElementById('btnStopRfLearn');
    const rfLastSniffedContainer = document.getElementById('rfLastSniffedContainer');

    const btnRefreshRelays = document.getElementById('btnRefreshRelays');
    const relaysTableBody = document.getElementById('relaysTableBody');
    const relayConfigForm = document.getElementById('relayConfigForm');
    const relayZoneSelect = document.getElementById('relayZoneSelect');
    const relayNameInput = document.getElementById('relayNameInput');
    const relayCodeOnInput = document.getElementById('relayCodeOnInput');
    const relayCodeOffInput = document.getElementById('relayCodeOffInput');
    const btnGenRelayCodes = document.getElementById('btnGenRelayCodes');
    const btnPairRelayOn = document.getElementById('btnPairRelayOn');
    const btnPairRelayOff = document.getElementById('btnPairRelayOff');
    const btnTestRelayOn = document.getElementById('btnTestRelayOn');
    const btnTestRelayOff = document.getElementById('btnTestRelayOff');
    const pairStatusIndicator = document.getElementById('pairStatusIndicator');
    const pairStatusMsg = document.getElementById('pairStatusMsg');

    let pairTimer = null;
    let lastRfEdgeCount = null;

    function formatTime(ts) {
        if (!ts) return 'ніколи';
        const d = new Date(ts * 1000);
        return d.toLocaleTimeString('uk-UA', { hour: '2-digit', minute: '2-digit', second: '2-digit' });
    }

    function loadRfStatus() {
        if (sessionStorage.getItem('sg_admin_auth') !== 'true') return;
        fetch('/api/rf/status')
            .then(res => res.json())
            .then(data => {
                if (!data.success) return;
                if (data.data === 'unavailable' || !data.rf_status || !data.diagnostics) {
                    if (rfMarcStateText) rfMarcStateText.textContent = 'Немає даних';
                    if (rfMarcStateBadge) rfMarcStateBadge.style.color = '#94a3b8';
                    if (rfMarcStateDesc) rfMarcStateDesc.textContent = 'Радіомодуль CC1101 недоступний або не надіслав телеметрію';
                    if (rfExactFreqText) rfExactFreqText.textContent = 'Немає даних';
                    if (rfFreqRegsText) rfFreqRegsText.textContent = 'FREQ[2..0]: немає даних';
                    if (rfModulationText) rfModulationText.textContent = 'Немає даних';
                    if (rfFilterText) rfFilterText.textContent = 'Немає даних';
                    if (rfEdgeCountText) rfEdgeCountText.textContent = '--';
                    if (rfGdoLevelText) rfGdoLevelText.textContent = 'GDO0: немає даних';
                    if (rfHwSummaryText) rfHwSummaryText.textContent = 'CC1101: немає даних';
                    return;
                }
                const m = data.metrics || {};
                const rf = data.rf_status || {};
                const diag = data.diagnostics || {};

                // 1. Оновлення блоку апаратної діагностики CC1101
                if (rfMarcStateText) {
                    const marcName = diag.marc_state_name || (rf.marc !== undefined ? `0x${Number(rf.marc).toString(16).toUpperCase()}` : '0x0D');
                    rfMarcStateText.textContent = `${marcName} (${diag.marc_state_desc || 'Прийом активний'})`;
                    if (rfMarcStateBadge) {
                        const isRx = marcName === 'RX';
                        rfMarcStateBadge.style.color = isRx ? 'var(--success)' : (marcName === 'TX' ? '#3b82f6' : '#eab308');
                    }
                }
                if (rfMarcStateDesc && diag.marc_state_desc) {
                    rfMarcStateDesc.textContent = diag.marc_state_desc;
                }

                // Частота
                if (rfExactFreqText) {
                    const freq = diag.frequency_mhz || (rf.f ? ((rf.f[0] << 16 | rf.f[1] << 8 | rf.f[2]) * 26.0 / 65536.0).toFixed(3) : 433.92);
                    rfExactFreqText.textContent = `${Number(freq).toFixed(3)} МГц`;
                }
                if (rfFreqRegsText) {
                    const fRegs = diag.frequency_registers || rf.f || [16, 176, 113];
                    rfFreqRegsText.textContent = `FREQ[2..0]: 0x${Number(fRegs[0]).toString(16).toUpperCase()}, 0x${Number(fRegs[1]).toString(16).toUpperCase()}, 0x${Number(fRegs[2]).toString(16).toUpperCase()}`;
                }

                // Модуляція
                if (rfModulationText) {
                    rfModulationText.textContent = diag.modulation || 'ASK / OOK (Пульти)';
                }
                if (rfFilterText) {
                    rfFilterText.textContent = `RxBW: ${diag.filter_bandwidth_khz || 325} кГц • Асинхронний режим`;
                }

                // Лічильник фронтів / імпульсів з анімацією спалаху
                const currentEdges = diag.edge_count !== undefined ? diag.edge_count : (rf.edges || 0);
                if (rfEdgeCountText) {
                    rfEdgeCountText.textContent = Number(currentEdges).toLocaleString('uk-UA');
                }
                if (typeof lastRfEdgeCount === 'number' && currentEdges > lastRfEdgeCount && rfEdgeDeltaBadge) {
                    const diff = currentEdges - lastRfEdgeCount;
                    rfEdgeDeltaBadge.textContent = `+${diff} імпульсів`;
                    rfEdgeDeltaBadge.style.display = 'inline-block';
                    rfEdgeDeltaBadge.style.background = 'rgba(56, 189, 248, 0.25)';
                    rfEdgeDeltaBadge.style.color = '#38bdf8';
                    if (rfLivePulseDot) rfLivePulseDot.style.background = '#38bdf8';
                    if (rfLivePulseText) rfLivePulseText.textContent = `📡 Вловлено радіосигнал (+${diff} фронтів)!`;
                    setTimeout(() => {
                        if (rfEdgeDeltaBadge) rfEdgeDeltaBadge.style.display = 'none';
                        if (rfLivePulseDot) rfLivePulseDot.style.background = '#22c55e';
                        if (rfLivePulseText) rfLivePulseText.textContent = 'Синтезатор у захваті (RX)';
                    }, 2500);
                }
                lastRfEdgeCount = currentEdges;

                if (rfGdoLevelText) {
                    const gdoVal = diag.gdo0_level !== undefined ? diag.gdo0_level : (rf.gdo0 || 0);
                    const rssiVal = diag.rssi_dbm !== undefined ? diag.rssi_dbm : (rf.rssi || -138);
                    rfGdoLevelText.textContent = `GDO0 рівень: ${gdoVal} • RSSI: ${rssiVal} dBm`;
                }

                if (rfHwSummaryText) {
                    const spiInfo = diag.spi_status || 'Bit-Bang SPI 500 кГц ✅';
                    const chipInfo = diag.chip_version || 'TI CC1101 (v0x14)';
                    const patableStr = diag.patable ? ` • PA: ${diag.patable}` : '';
                    const agcStr = diag.agc_formatted ? ` • AGC: ${diag.agc_formatted}` : '';
                    rfHwSummaryText.textContent = `${chipInfo} • ${spiInfo} • GDO0: GPIO 7${patableStr}${agcStr}`;
                }

                // Статус режиму навчання (RF Learn)
                const learn = data.learning || diag.learning || {};
                const isLearning = Boolean(learn.learning);
                if (rfLearnStatusSummary) {
                    if (isLearning) {
                        const rem = learn.remaining_sec !== undefined ? learn.remaining_sec : '...';
                        rfLearnStatusSummary.innerHTML = `⏱️ <strong style="color: #38bdf8;">Режим навчання АКТИВНИЙ (${rem} с)</strong>. Натисніть кнопку на пульті біля антени!`;
                    } else {
                        rfLearnStatusSummary.textContent = 'Режим навчання неактивний. Натисніть кнопку нижче та піднесіть пульт до антени.';
                    }
                }
                if (btnStartRfLearn120) btnStartRfLearn120.style.display = isLearning ? 'none' : 'inline-block';
                if (btnStopRfLearn) btnStopRfLearn.style.display = isLearning ? 'inline-block' : 'none';

                // Останній перехоплений сигнал пульта
                const lastSniffed = diag.last_captured || data.last_rf_sniffed || rf.last_sniffed;
                if (rfLastSniffedContainer) {
                    if (lastSniffed && lastSniffed.code) {
                        const codeHex = lastSniffed.hex || ('0x' + Number(lastSniffed.code).toString(16).toUpperCase());
                        rfLastSniffedContainer.innerHTML = `
                            <div style="background: rgba(34,197,94,0.1); border: 1px solid #22c55e; border-radius: 6px; padding: 8px 12px; display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 8px;">
                                <div>
                                    <span style="font-weight: 800; color: #22c55e; font-size: 14px;">${escapeHtml(codeHex)}</span> 
                                    <span style="color: #fff; font-weight: 600;">(${lastSniffed.code})</span>
                                    <div style="font-size: 11px; color: var(--text-muted); margin-top: 2px;">
                                        Протокол: ${lastSniffed.protocol || 1} • Біти: ${lastSniffed.bits || 24} • Затримка: ${lastSniffed.delay || 320} мкс
                                    </div>
                                </div>
                                <div style="display: flex; gap: 6px; flex-wrap: wrap;">
                                    <button type="button" class="btn-sm btn-quick-map" data-code="${lastSniffed.code}" data-hex="${escapeHtml(codeHex)}" data-protocol="${lastSniffed.protocol || 1}" data-bits="${lastSniffed.bits || 24}" data-delay="${lastSniffed.delay || 320}" style="background: rgba(56, 189, 248, 0.2); color: #38bdf8; border: 1px solid rgba(56, 189, 248, 0.5); cursor: pointer;">
                                        🔗 Прив'язати кнопку до реле
                                    </button>
                                    <button type="button" class="btn-sm btn-fill-sniffed" data-code="${lastSniffed.code}" style="background: rgba(34,197,94,0.2); color: #22c55e; border: 1px solid #22c55e; cursor: pointer;">
                                        📋 Вставити у форму реле
                                    </button>
                                </div>
                            </div>
                        `;
                    } else {
                        rfLastSniffedContainer.innerHTML = '<span class="text-muted">Очікування сигналу... Натисніть кнопку на пульті біля антени.</span>';
                    }
                }

                // 2. Оновлення стандартних карток
                if (statRfModuleStatus) {
                    const ok = rf.cc1101 !== false && (diag.available !== false);
                    statRfModuleStatus.innerHTML = ok ? '🟢 Онлайн (433.92 МГц)' : '🔴 Офлайн';
                    statRfModuleStatus.style.color = ok ? 'var(--success)' : 'var(--danger)';
                }
                if (statRfRssi) {
                    const rssiNum = diag.rssi_dbm !== undefined ? diag.rssi_dbm : rf.rssi;
                    statRfRssi.textContent = (rssiNum !== undefined && rssiNum !== null) ? `Сигнал (RSSI): ${rssiNum} dBm` : 'Сигнал: готовність';
                }
                if (statRfTxCount) statRfTxCount.textContent = m.tx_count || 0;
                if (statRfRxCount) statRfRxCount.textContent = m.rx_count || 0;
                if (statRfDedupCount) statRfDedupCount.textContent = m.burst_dedup_count || 0;

                if (statRfLastTx) {
                    statRfLastTx.textContent = m.last_tx_time ? `Остання: ${formatTime(m.last_tx_time)}` : 'Остання: ніколи';
                }
                if (statRfLastRx) {
                    statRfLastRx.textContent = m.last_rx_time ? `Остання: ${formatTime(m.last_rx_time)}` : 'Остання: ніколи';
                }

                if (rfActivityTableBody && data.activity) {
                    if (data.activity.length === 0) {
                        rfActivityTableBody.innerHTML = '<tr><td colspan="7" class="text-muted">Немає зафіксованих подій в ефірі</td></tr>';
                    } else {
                        rfActivityTableBody.innerHTML = data.activity.map(item => {
                            const isTx = item.direction === 'TX';
                            const dirBadge = isTx 
                                ? '<span class="badge" style="background:#2563eb; color:#fff;">TX ⬆️ Передача</span>' 
                                : '<span class="badge" style="background:#059669; color:#fff;">RX ⬇️ Прийом</span>';
                            const actBadge = item.is_repeat 
                                ? '<span class="badge" style="background:rgba(255,255,255,0.1); color:#cbd5e1;">Повтор (Burst)</span>' 
                                : (item.action === 'off' ? '<span class="badge" style="background:#ef4444; color:#fff;">OFF</span>' : (item.action === 'on' ? '<span class="badge" style="background:#22c55e; color:#fff;">ON</span>' : `<span class="badge" style="background:rgba(255,255,255,0.1); color:#cbd5e1;">${escapeHtml(item.action)}</span>`));
                            const mapAction = (!isTx && item.code)
                                ? `<button class="btn-sm btn-quick-map" data-code="${item.code}" data-hex="${escapeHtml(item.hex)}" data-protocol="${item.protocol || 1}" data-bits="${item.bits || 24}" data-delay="${item.delay || 320}" style="padding:2px 8px; font-size:11px; background:rgba(56,189,248,0.2); color:#38bdf8; border:1px solid rgba(56,189,248,0.4); cursor:pointer;">🔗 Прив'язати</button>`
                                : '<span class="text-muted">—</span>';
                            return `
                                <tr>
                                    <td><strong>${escapeHtml(item.time)}</strong></td>
                                    <td>${dirBadge}</td>
                                    <td><code>${escapeHtml(item.hex)}</code> <span class="text-muted">(${item.code})</span></td>
                                    <td>${escapeHtml(item.zone_title || item.zone || '—')}</td>
                                    <td>${actBadge}</td>
                                    <td><small>${escapeHtml(item.details || '—')}</small></td>
                                    <td>${mapAction}</td>
                                </tr>
                            `;
                        }).join('');
                    }
                }
            })
            .catch(() => {});
    }

    function loadRelays() {
        fetch('/api/rf/relays')
            .then(res => res.json())
            .then(data => {
                if (!data.success || !relaysTableBody) return;
                const relays = Object.values(data.relays || {});
                if (relays.length === 0) {
                    relaysTableBody.innerHTML = '<tr><td colspan="6" class="text-muted">Немає прив\'язаних радіореле</td></tr>';
                    return;
                }
                relaysTableBody.innerHTML = relays.map(r => {
                    const onHex = r.code_on_hex || ('0x' + Number(r.code_on).toString(16).toUpperCase());
                    const offHex = r.code_off_hex || ('0x' + Number(r.code_off).toString(16).toUpperCase());
                    const lastAct = r.last_action ? `${r.last_action.toUpperCase()} (${formatTime(r.last_switched)})` : 'Не вмикалось';
                    return `
                        <tr>
                            <td><strong>${escapeHtml(r.name)}</strong></td>
                            <td><code>${escapeHtml(r.zone)}</code></td>
                            <td><span style="color:var(--success)">${onHex}</span> <small class="text-muted">(${r.code_on})</small></td>
                            <td><span style="color:var(--danger)">${offHex}</span> <small class="text-muted">(${r.code_off})</small></td>
                            <td><small>${lastAct}</small></td>
                            <td>
                                <div style="display:flex; gap:4px; flex-wrap:wrap;">
                                    <button class="btn-sm btn-relay-test" data-id="${escapeHtml(r.id)}" data-action="on" title="Надіслати код ON">⚡ ON</button>
                                    <button class="btn-sm btn-relay-test" data-id="${escapeHtml(r.id)}" data-action="off" title="Надіслати код OFF">⚡ OFF</button>
                                    <button class="btn-sm btn-relay-pair" data-id="${escapeHtml(r.id)}" data-action="on" title="Сполучення коду ON з реле">📡 Pair ON</button>
                                    <button class="btn-sm btn-relay-pair" data-id="${escapeHtml(r.id)}" data-action="off" title="Сполучення коду OFF з реле">📡 Pair OFF</button>
                                    <button class="btn-sm btn-danger btn-relay-del" data-id="${escapeHtml(r.id)}" title="Видалити реле">🗑️</button>
                                </div>
                            </td>
                        </tr>
                    `;
                }).join('');
            })
            .catch(() => {});
    }

    function loadMappings() {
        fetch('/api/rf/mappings')
            .then(res => res.json())
            .then(data => {
                const mappingsTableBody = document.getElementById('mappingsTableBody');
                if (!data.success || !mappingsTableBody) return;
                const mappings = Object.values(data.mappings || {});
                if (mappings.length === 0) {
                    mappingsTableBody.innerHTML = '<tr><td colspan="6" class="text-muted">Немає прив\'язаних кнопок пультів. Натисніть кнопку на пульті та прив\'яжіть її вище.</td></tr>';
                    return;
                }
                mappingsTableBody.innerHTML = mappings.map(m => {
                    const hexVal = m.hex || ('0x' + Number(m.code).toString(16).toUpperCase());
                    const lastTrig = m.last_triggered ? formatTime(m.last_triggered) : 'Не спрацьовувала';
                    return `
                        <tr>
                            <td><strong>${escapeHtml(m.name || 'Кнопка пульта')}</strong></td>
                            <td><code>${escapeHtml(hexVal)}</code> <small class="text-muted">(${m.code})</small></td>
                            <td><span class="badge" style="background:#2563eb; color:#fff;">${escapeHtml(m.zone)}</span></td>
                            <td><span class="badge" style="background:#ef4444; color:#fff;">OFF (Вимкнення)</span></td>
                            <td><small>${lastTrig}</small></td>
                            <td>
                                <button class="btn-sm btn-danger btn-mapping-del" data-code="${m.code}" title="Видалити прив'язку кнопки">🗑️ Видалити</button>
                            </td>
                        </tr>
                    `;
                }).join('');
            })
            .catch(() => {});
    }

    // Event delegation for zone buttons & relay action buttons
    document.addEventListener('click', (e) => {
        const btnDelMapping = e.target.closest('.btn-mapping-del');
        if (btnDelMapping) {
            const code = btnDelMapping.getAttribute('data-code');
            if (code && confirm(`Видалити прив'язку кнопки з кодом ${code}?`)) {
                fetch(`/api/rf/mappings/${encodeURIComponent(code)}`, { method: 'DELETE' })
                    .then(res => res.json())
                    .then(d => {
                        if (d.success) {
                            loadMappings();
                            loadRfStatus();
                        } else {
                            alert('Помилка видалення: ' + (d.error || ''));
                        }
                    })
                    .catch(err => alert('Помилка запиту: ' + err.message));
            }
            return;
        }

        const btnQuickMap = e.target.closest('.btn-quick-map');
        if (btnQuickMap) {
            const code = btnQuickMap.getAttribute('data-code');
            const hex = btnQuickMap.getAttribute('data-hex');
            const proto = btnQuickMap.getAttribute('data-protocol') || '1';
            const bits = btnQuickMap.getAttribute('data-bits') || '24';
            const delay = btnQuickMap.getAttribute('data-delay') || '320';
            const codeInput = document.getElementById('mappingCodeInput');
            const nameInput = document.getElementById('mappingNameInput');
            const container = document.getElementById('mappingFormContainer');
            const formEl = document.getElementById('rfMappingForm');

            if (codeInput) codeInput.value = code || hex || '';
            if (nameInput) nameInput.value = `Кнопка ${hex || code}`;
            if (formEl) {
                formEl.dataset.protocol = proto;
                formEl.dataset.bits = bits;
                formEl.dataset.delay = delay;
            }
            if (container) {
                container.scrollIntoView({ behavior: 'smooth', block: 'center' });
                container.style.borderColor = '#22c55e';
                container.style.boxShadow = '0 0 14px rgba(34, 197, 94, 0.4)';
                setTimeout(() => {
                    container.style.borderColor = 'rgba(56, 189, 248, 0.25)';
                    container.style.boxShadow = 'none';
                }, 2500);
            }
            if (nameInput) nameInput.focus();
            return;
        }
        const btnZone = e.target.closest('.btn-zone-action');
        if (btnZone) {
            const zone = btnZone.getAttribute('data-zone');
            const action = btnZone.getAttribute('data-action');
            if (!zone || !action) return;

            btnZone.disabled = true;
            fetch('/api/device/zone/control', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ zone: zone, action: action })
            })
            .then(res => res.json())
            .then(d => {
                btnZone.disabled = false;
                if (d.success) {
                    loadRfStatus();
                    loadRelays();
                } else {
                    alert('Помилка: ' + (d.error || 'не вдалося виконати команду'));
                }
            })
            .catch(err => {
                btnZone.disabled = false;
                alert('Помилка запиту: ' + err.message);
            });
            return;
        }

        const btnTest = e.target.closest('.btn-relay-test');
        if (btnTest) {
            const rId = btnTest.getAttribute('data-id');
            const act = btnTest.getAttribute('data-action');
            btnTest.disabled = true;
            fetch(`/api/rf/relays/${rId}/test`, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ action: act })
            })
            .then(res => res.json())
            .then(d => {
                btnTest.disabled = false;
                if (d.success) {
                    loadRfStatus();
                    loadRelays();
                } else {
                    alert('Помилка тестування реле: ' + (d.error || ''));
                }
            })
            .catch(err => {
                btnTest.disabled = false;
                alert('Помилка запиту: ' + err.message);
            });
            return;
        }

        const btnPair = e.target.closest('.btn-relay-pair');
        if (btnPair) {
            const rId = btnPair.getAttribute('data-id');
            const act = btnPair.getAttribute('data-action');
            startPairingRelay(rId, act);
            return;
        }

        const btnDel = e.target.closest('.btn-relay-del');
        if (btnDel) {
            const rId = btnDel.getAttribute('data-id');
            if (confirm(`Ви впевнені, що бажаєте видалити радіореле "${rId}"?`)) {
                fetch(`/api/rf/relays/${rId}`, { method: 'DELETE' })
                    .then(res => res.json())
                    .then(d => {
                        if (d.success) {
                            loadRelays();
                        } else {
                            alert('Помилка видалення: ' + (d.error || ''));
                        }
                    })
                    .catch(err => alert('Помилка запиту: ' + err.message));
            }
            return;
        }
    });

    function startPairingRelay(relayId, action = 'on') {
        if (pairTimer) clearInterval(pairTimer);
        if (pairStatusIndicator && pairStatusMsg) {
            pairStatusIndicator.style.display = 'block';
            let remain = 15;
            pairStatusMsg.textContent = `📡 Трансляція коду ${action.toUpperCase()} для реле (${remain}с)... Утримуйте кнопку навчання на радіореле!`;

            pairTimer = setInterval(() => {
                remain -= 1;
                if (remain <= 0) {
                    clearInterval(pairTimer);
                    pairStatusMsg.textContent = '✅ Сполучення завершено. Перевірте роботу реле кнопками "⚡ Тест ON/OFF"!';
                    setTimeout(() => { if (pairStatusIndicator) pairStatusIndicator.style.display = 'none'; }, 4000);
                } else {
                    pairStatusMsg.textContent = `📡 Трансляція коду ${action.toUpperCase()} для реле (${remain}с)... Утримуйте кнопку навчання на радіореле!`;
                }
            }, 1000);
        }

        fetch(`/api/rf/relays/${relayId}/pair`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ action: action, duration: 15 })
        })
        .then(res => res.json())
        .then(d => {
            if (d.success) {
                loadRfStatus();
            } else {
                alert('Помилка запуску сполучення: ' + (d.error || ''));
            }
        })
        .catch(err => alert('Помилка: ' + err.message));
    }

    if (btnRefreshRfActivity) {
        btnRefreshRfActivity.addEventListener('click', () => loadRfStatus());
    }

    function handleClearRfActivity() {
        fetch('/api/rf/activity/clear', { method: 'POST' })
            .then(res => res.json())
            .then(data => {
                if (data.success) {
                    if (rfActivityTableBody) {
                        rfActivityTableBody.innerHTML = '<tr><td colspan="7" class="text-muted">Журнал очищено. Очікування нових сигналів 433 МГц...</td></tr>';
                    }
                    if (rfLastSniffedContainer) {
                        rfLastSniffedContainer.innerHTML = '<span class="text-muted">Журнал очищено. Натисніть кнопку на пульті біля антени...</span>';
                    }
                    if (statRfRxCount) statRfRxCount.textContent = '0';
                    if (statRfTxCount) statRfTxCount.textContent = '0';
                    if (statRfDedupCount) statRfDedupCount.textContent = '0';
                    loadRfStatus();
                } else {
                    alert('Помилка очищення журналу: ' + (data.error || 'невідомо'));
                }
            })
            .catch(err => alert('Помилка запиту: ' + err.message));
    }

    if (btnClearRfActivity) {
        btnClearRfActivity.addEventListener('click', handleClearRfActivity);
    }

    if (btnClearRfCaptured) {
        btnClearRfCaptured.addEventListener('click', handleClearRfActivity);
    }

    if (btnRefreshRelays) {
        btnRefreshRelays.addEventListener('click', () => {
            loadRelays();
            loadMappings();
        });
    }

    if (btnRfDiag) {
        btnRfDiag.addEventListener('click', () => {
            fetch('/api/rf/diag', { method: 'POST' })
                .then(res => res.json())
                .then(() => {
                    alert('Запит апаратної діагностики CC1101 надіслано до ESP32. Оновлення...');
                    setTimeout(loadRfStatus, 1000);
                })
                .catch(err => alert('Помилка: ' + err.message));
        });
    }

    if (btnGenRelayCodes) {
        btnGenRelayCodes.addEventListener('click', () => {
            const baseCode = Math.floor(15800000 + Math.random() * 50000);
            if (relayCodeOnInput) relayCodeOnInput.value = baseCode;
            if (relayCodeOffInput) relayCodeOffInput.value = baseCode + 1;
        });
    }

    if (btnPairRelayOn) {
        btnPairRelayOn.addEventListener('click', () => {
            const code = relayCodeOnInput ? relayCodeOnInput.value : '';
            if (!code) { alert('Спочатку введіть або згенеруйте код ON'); return; }
            triggerDirectPair(code, 'ON');
        });
    }

    if (btnPairRelayOff) {
        btnPairRelayOff.addEventListener('click', () => {
            const code = relayCodeOffInput ? relayCodeOffInput.value : '';
            if (!code) { alert('Спочатку введіть або згенеруйте код OFF'); return; }
            triggerDirectPair(code, 'OFF');
        });
    }

    function triggerDirectPair(code, actName) {
        if (pairTimer) clearInterval(pairTimer);
        if (pairStatusIndicator && pairStatusMsg) {
            pairStatusIndicator.style.display = 'block';
            let remain = 15;
            pairStatusMsg.textContent = `📡 Безперервна трансляція коду ${code} (${actName}) [${remain}с]... Утримуйте кнопку на реле!`;

            pairTimer = setInterval(() => {
                remain -= 1;
                if (remain <= 0) {
                    clearInterval(pairTimer);
                    pairStatusMsg.textContent = '✅ Трансляцію коду сполучення завершено.';
                    setTimeout(() => { if (pairStatusIndicator) pairStatusIndicator.style.display = 'none'; }, 4000);
                } else {
                    pairStatusMsg.textContent = `📡 Безперервна трансляція коду ${code} (${actName}) [${remain}с]... Утримуйте кнопку на реле!`;
                }
            }, 1000);
        }

        fetch('/api/rf/pair', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ duration: 15, code: Number(code) })
        })
        .then(res => res.json())
        .then(() => loadRfStatus())
        .catch(err => alert('Помилка: ' + err.message));
    }

    if (btnTestRelayOn) {
        btnTestRelayOn.addEventListener('click', () => {
            const code = relayCodeOnInput ? relayCodeOnInput.value : '';
            const zone = relayZoneSelect ? relayZoneSelect.value : '';
            if (!code) { alert('Введіть код ON для тесту'); return; }
            fetch('/api/rf/transmit', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ code: Number(code), zone: zone, action: 'on', name: 'Тест ON' })
            })
            .then(res => res.json())
            .then(d => {
                if (d.success) loadRfStatus();
                else alert('Помилка передачі: ' + (d.error || ''));
            })
            .catch(err => alert('Помилка: ' + err.message));
        });
    }

    if (btnTestRelayOff) {
        btnTestRelayOff.addEventListener('click', () => {
            const code = relayCodeOffInput ? relayCodeOffInput.value : '';
            const zone = relayZoneSelect ? relayZoneSelect.value : '';
            if (!code) { alert('Введіть код OFF для тесту'); return; }
            fetch('/api/rf/transmit', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ code: Number(code), zone: zone, action: 'off', name: 'Тест OFF' })
            })
            .then(res => res.json())
            .then(d => {
                if (d.success) loadRfStatus();
                else alert('Помилка передачі: ' + (d.error || ''));
            })
            .catch(err => alert('Помилка: ' + err.message));
        });
    }

    if (relayConfigForm) {
        relayConfigForm.addEventListener('submit', (e) => {
            e.preventDefault();
            const zone = relayZoneSelect ? relayZoneSelect.value : '';
            const name = (relayNameInput ? relayNameInput.value : '').trim();
            const codeOn = relayCodeOnInput ? relayCodeOnInput.value : '';
            const codeOff = relayCodeOffInput ? relayCodeOffInput.value : '';
            if (!zone || !name || !codeOn || !codeOff) {
                alert('Заповніть усі поля форми');
                return;
            }

            const payload = {
                zone: zone,
                name: name,
                code_on: Number(codeOn),
                code_off: Number(codeOff),
                protocol: 1,
                bits: 24,
                delay: 320,
                enabled: true
            };

            fetch('/api/rf/relays', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify(payload)
            })
            .then(res => res.json())
            .then(d => {
                if (d.success) {
                    alert(`✅ Радіореле "${name}" для зони "${zone}" успішно збережено!`);
                    relayConfigForm.reset();
                    loadRelays();
                    loadRfStatus();
                } else {
                    alert('Помилка збереження реле: ' + (d.error || ''));
                }
            })
            .catch(err => alert('Помилка: ' + err.message));
        });
    }

    if (btnStartRfLearn) {
        btnStartRfLearn.addEventListener('click', () => {
            btnStartRfLearn.disabled = true;
            if (rfLearnStatusBox && rfLearnStatusText) {
                rfLearnStatusBox.style.display = 'block';
                rfLearnStatusText.textContent = '📡 Запуск режиму навчання... Натисніть кнопку на фізичному пульті 433 МГц!';
            }

            fetch('/api/rf/learn/start', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ duration: 30 })
            })
            .then(res => res.json())
            .then(d => {
                if (d.success) {
                    let pollCount = 0;
                    const learnPoll = setInterval(() => {
                        pollCount += 1;
                        fetch('/api/rf/learn/status')
                            .then(r => r.json())
                            .then(sd => {
                                if (sd.success && sd.status) {
                                    const st = sd.status;
                                    if (st.learning_active) {
                                        rfLearnStatusText.textContent = `🎯 Режим навчання активний (${st.remaining_sec}с). Захоплено сигналів: ${st.captured_count}. Натисніть кнопку пульта!`;
                                    } else {
                                        clearInterval(learnPoll);
                                        btnStartRfLearn.disabled = false;
                                        rfLearnStatusText.textContent = `✅ Режим навчання завершено. Захоплено кодів: ${st.captured_count}. Перевірте журнал активності.`;
                                        loadRfStatus();
                                    }
                                }
                            })
                            .catch(() => {});

                        if (pollCount > 35) {
                            clearInterval(learnPoll);
                            btnStartRfLearn.disabled = false;
                        }
                    }, 1000);
                } else {
                    btnStartRfLearn.disabled = false;
                    alert('Не вдалося запустити режим навчання: ' + (d.error || ''));
                }
            })
            .catch(err => {
                btnStartRfLearn.disabled = false;
                alert('Помилка: ' + err.message);
            });
        });
    }

    if (btnStartRfLearn120) {
        btnStartRfLearn120.addEventListener('click', () => {
            btnStartRfLearn120.disabled = true;
            fetch('/api/rf/learn/start', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ duration: 120 })
            })
            .then(res => res.json())
            .then(d => {
                btnStartRfLearn120.disabled = false;
                if (d.success) {
                    loadRfStatus();
                } else {
                    alert('Не вдалося запустити режим навчання: ' + (d.error || ''));
                }
            })
            .catch(err => {
                btnStartRfLearn120.disabled = false;
                alert('Помилка: ' + err.message);
            });
        });
    }

    if (btnStopRfLearn) {
        btnStopRfLearn.addEventListener('click', () => {
            btnStopRfLearn.disabled = true;
            fetch('/api/rf/learn/stop', { method: 'POST' })
            .then(res => res.json())
            .then(d => {
                btnStopRfLearn.disabled = false;
                if (d.success) {
                    loadRfStatus();
                }
            })
            .catch(() => {
                btnStopRfLearn.disabled = false;
            });
        });
    }

    // Клік на кнопку "Вставити у форму реле" із перехопленого коду
    document.addEventListener('click', (e) => {
        const btnFill = e.target.closest('.btn-fill-sniffed');
        if (btnFill) {
            const code = btnFill.getAttribute('data-code');
            if (code) {
                const numCode = parseInt(code, 10);
                if (relayCodeOnInput) relayCodeOnInput.value = numCode;
                if (relayCodeOffInput) relayCodeOffInput.value = numCode;
                if (relayNameInput && !relayNameInput.value) {
                    relayNameInput.value = 'Пульт 433 МГц';
                }
                const formEl = document.getElementById('relayConfigForm');
                if (formEl) {
                    formEl.scrollIntoView({ behavior: 'smooth', block: 'center' });
                    formEl.style.transition = 'box-shadow 0.3s ease';
                    formEl.style.boxShadow = '0 0 15px rgba(34, 197, 94, 0.4)';
                    setTimeout(() => { formEl.style.boxShadow = ''; }, 1500);
                }
            }
        }
    });

    // Обробка форми прив'язки кнопки пульта
    const rfMappingForm = document.getElementById('rfMappingForm');
    if (rfMappingForm) {
        rfMappingForm.addEventListener('submit', (e) => {
            e.preventDefault();
            const codeInput = document.getElementById('mappingCodeInput');
            const nameInput = document.getElementById('mappingNameInput');
            const zoneSelect = document.getElementById('mappingZoneSelect');
            const statusMsg = document.getElementById('mappingStatusMsg');

            let rawCode = (codeInput ? codeInput.value : '').trim();
            let codeVal = (rawCode.startsWith('0x') || rawCode.startsWith('0X'))
                ? parseInt(rawCode, 16)
                : parseInt(rawCode, 10);

            if (!codeVal || isNaN(codeVal)) {
                alert('Вкажіть коректний код кнопки пульта (числовий або HEX)');
                return;
            }

            const payload = {
                code: codeVal,
                name: (nameInput ? nameInput.value : '').trim() || `Кнопка ${rawCode}`,
                zone: zoneSelect ? zoneSelect.value : 'basement_light',
                action: 'off',
                protocol: parseInt(rfMappingForm.dataset.protocol || '1', 10),
                bits: parseInt(rfMappingForm.dataset.bits || '24', 10),
                delay: parseInt(rfMappingForm.dataset.delay || '320', 10),
                sync_relay: true
            };

            fetch('/api/rf/mappings', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify(payload)
            })
            .then(res => res.json())
            .then(d => {
                if (d.success) {
                    if (statusMsg) {
                        statusMsg.style.display = 'block';
                        statusMsg.style.color = '#22c55e';
                        statusMsg.textContent = `✅ Кнопку "${payload.name}" (${payload.code}) прив'язано до зони "${payload.zone}" (RX + TX реле)!`;
                        setTimeout(() => { if (statusMsg) statusMsg.style.display = 'none'; }, 4000);
                    }
                    if (nameInput) nameInput.value = '';
                    if (codeInput) codeInput.value = '';
                    loadMappings();
                    loadRelays();
                    loadRfStatus();
                } else {
                    alert('Помилка збереження прив\'язки: ' + (d.error || 'невідомо'));
                }
            })
            .catch(err => alert('Помилка: ' + err.message));
        });
    }

    const btnRefreshMappings = document.getElementById('btnRefreshMappings');
    if (btnRefreshMappings) {
        btnRefreshMappings.addEventListener('click', () => loadMappings());
    }

    // Автоматичне періодичне опитування радіотракту лише в активній авторизованій Адмінці
    setInterval(() => {
        if (sessionStorage.getItem('sg_admin_auth') === 'true' && document.getElementById('adminTab')?.classList.contains('active')) {
            loadRfStatus();
        }
    }, 3500);

    // --- OVERVIEW INTERACTIVE CONTROLS (Lighting 4 RF Zones, Media Now, AI Quick Command) ---
    function applyOverviewZoneUi(btnId, statusId, isOn, idleText = 'Вимкнено') {
        const btn = document.getElementById(btnId);
        const sub = document.getElementById(statusId);
        if (btn) {
            btn.classList.toggle('is-on', Boolean(isOn));
            btn.setAttribute('aria-checked', isOn ? 'true' : 'false');
            const row = btn.closest('.lighting-row');
            if (row) row.classList.toggle('is-on', Boolean(isOn));
        }
        if (sub) sub.textContent = isOn ? 'Увімкнено' : idleText;
    }

    function bindOverviewZoneToggle(btnId, statusId, zone, idleText = 'Вимкнено') {
        const btn = document.getElementById(btnId);
        if (!btn) return;
        btn.addEventListener('click', () => {
            const nextAction = btn.classList.contains('is-on') ? 'off' : 'on';
            const sub = document.getElementById(statusId);
            if (sub) sub.textContent = nextAction === 'on' ? 'Вмикаю...' : 'Вимикаю...';
            btn.disabled = true;
            fetch('/api/device/zone/control', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ zone, action: nextAction })
            })
            .then(r => r.json())
            .then(d => {
                if (d.success) {
                    const zones = d.zones || {};
                    const isOn = Object.prototype.hasOwnProperty.call(zones, zone)
                        ? Boolean(zones[zone])
                        : (nextAction === 'on');
                    applyOverviewZoneUi(btnId, statusId, isOn, idleText);
                } else if (sub && d.error) {
                    sub.textContent = d.error;
                }
                updateTelemetry();
            })
            .catch(() => {
                if (sub) sub.textContent = 'Помилка зв\'язку';
            })
            .finally(() => { btn.disabled = false; });
        });
    }

    bindOverviewZoneToggle('ovToggleBasement', 'ovStatusBasement', 'basement_light', 'Вимкнено');
    bindOverviewZoneToggle('ovToggleFan', 'ovStatusFan', 'basement_fan', 'Вимкнено');
    bindOverviewZoneToggle('ovToggleKitchen', 'ovStatusKitchen', 'floor2_kitchen', 'Вимкнено');
    bindOverviewZoneToggle('ovToggleLivingRoom', 'ovStatusLivingRoom', 'floor2_living_room', 'Вимкнено');

    const ovBtnAllLightsOff = document.getElementById('ovBtnAllLightsOff');
    if (ovBtnAllLightsOff) {
        ovBtnAllLightsOff.addEventListener('click', () => {
            ovBtnAllLightsOff.disabled = true;
            fetch('/api/device/zone/control', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ zone: 'all', action: 'off' })
            })
            .then(r => r.json())
            .then(d => {
                if (d.success && d.zones) {
                    applyOverviewZoneUi('ovToggleBasement', 'ovStatusBasement', Boolean(d.zones.basement_light));
                    applyOverviewZoneUi('ovToggleKitchen', 'ovStatusKitchen', Boolean(d.zones.floor2_kitchen));
                    applyOverviewZoneUi('ovToggleLivingRoom', 'ovStatusLivingRoom', Boolean(d.zones.floor2_living_room));
                }
                updateTelemetry();
            })
            .catch(() => {})
            .finally(() => { ovBtnAllLightsOff.disabled = false; });
        });
    }

    const ovSpeakerPill = document.getElementById('ovSpeakerPill');
    if (ovSpeakerPill) {
        ovSpeakerPill.addEventListener('click', () => {
            const nameEl = document.getElementById('ovSpeakerName');
            const isJbl = nameEl && nameEl.textContent.includes('JBL');
            const targetFloor = isJbl ? 'floor1' : 'garage';
            fetch('/api/speaker/switch', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ floor: targetFloor, mac: targetFloor })
            })
            .then(() => updateSpeakerStatus())
            .catch(() => {});
        });
    }

    const ovMediaPlayBtn = document.getElementById('ovMediaPlayBtn');
    if (ovMediaPlayBtn) {
        ovMediaPlayBtn.addEventListener('click', () => {
            const isPlaying = ovMediaPlayBtn.dataset.playing === 'true';
            const action = isPlaying ? 'pause' : 'resume';
            fetch('/api/speaker/control', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ action })
            })
            .then(() => updateSpeakerStatus())
            .catch(() => {});
        });
    }

    const ovAiVoiceTrigger = document.getElementById('ovAiVoiceTrigger');
    if (ovAiVoiceTrigger) {
        ovAiVoiceTrigger.addEventListener('click', () => {
            activateMainTab('consoleTab');
            if (commandInput) commandInput.focus();
        });
    }

    const ovCommandForm = document.getElementById('ovCommandForm');
    const ovCommandInput = document.getElementById('ovCommandInput');
    if (ovCommandForm && ovCommandInput) {
        ovCommandForm.addEventListener('submit', (e) => {
            e.preventDefault();
            const text = ovCommandInput.value.trim();
            if (!text) return;
            ovCommandInput.value = '';
            activateMainTab('consoleTab');
            sendCommand(text);
        });
    }

    // --- LAPTOP WEBCAM LIVE & SNAPSHOT (#ovCameraCard) ---
    const ovCamFeed = document.getElementById('ovCameraFeed');
    const ovCamPlaceholder = document.getElementById('ovCameraPlaceholder');
    const ovCamStatus = document.getElementById('ovCameraStatus');
    const btnOvCamStream = document.getElementById('btnOvCamStream');
    const btnOvCamStop = document.getElementById('btnOvCamStop');
    const btnOvCamSnap = document.getElementById('btnOvCamSnap');
    const btnOvCamBasementTest = document.getElementById('btnOvCamBasementTest');
    const ovCamRelayMsg = document.getElementById('ovCamRelayMsg');

    function stopOvCamera() {
        if (ovCamFeed) {
            ovCamFeed.removeAttribute('src');
            ovCamFeed.src = '';
            ovCamFeed.style.display = 'none';
        }
        if (ovCamPlaceholder) {
            ovCamPlaceholder.textContent = 'Натисніть «▶ Увімкнути відео» або «📸 Кадр» для перегляду';
            ovCamPlaceholder.style.display = 'flex';
        }
        if (ovCamStatus) {
            ovCamStatus.textContent = 'Вимкнено';
            ovCamStatus.className = 'ov-camera-status';
        }
    }

    if (ovCamFeed) {
        ovCamFeed.addEventListener('load', () => {
            ovCamFeed.style.display = 'block';
            if (ovCamPlaceholder) ovCamPlaceholder.style.display = 'none';
        });
        ovCamFeed.addEventListener('error', () => {
            if (!ovCamFeed.getAttribute('src')) return;
            ovCamFeed.style.display = 'none';
            if (ovCamPlaceholder) {
                ovCamPlaceholder.textContent = 'Камера недоступна або не підключена (/dev/video0)';
                ovCamPlaceholder.style.display = 'flex';
            }
            if (ovCamStatus) {
                ovCamStatus.textContent = 'Недоступна';
                ovCamStatus.className = 'ov-camera-status error';
            }
        });
    }

    if (btnOvCamStream) {
        btnOvCamStream.addEventListener('click', () => {
            if (!ovCamFeed) return;
            if (ovCamStatus) {
                ovCamStatus.textContent = 'Live 8 FPS';
                ovCamStatus.className = 'ov-camera-status live';
            }
            if (ovCamPlaceholder) ovCamPlaceholder.style.display = 'none';
            ovCamFeed.style.display = 'block';
            ovCamFeed.src = `/api/camera/stream?t=${Date.now()}`;
        });
    }

    if (btnOvCamStop) {
        btnOvCamStop.addEventListener('click', stopOvCamera);
    }

    if (btnOvCamSnap) {
        btnOvCamSnap.addEventListener('click', () => {
            if (!ovCamFeed) return;
            if (ovCamStatus) {
                ovCamStatus.textContent = 'Кадр';
                ovCamStatus.className = 'ov-camera-status live';
            }
            ovCamFeed.style.display = 'block';
            if (ovCamPlaceholder) ovCamPlaceholder.style.display = 'none';
            ovCamFeed.src = `/api/camera/snapshot?t=${Date.now()}`;
        });
    }

    if (btnOvCamBasementTest) {
        let nextBasementAct = 'on';
        btnOvCamBasementTest.addEventListener('click', () => {
            const act = nextBasementAct;
            nextBasementAct = (act === 'on') ? 'off' : 'on';
            btnOvCamBasementTest.disabled = true;
            if (ovCamRelayMsg) ovCamRelayMsg.textContent = `Надсилання (${act.toUpperCase()})...`;
            fetch('/api/rf/relays/basement_light/test', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ action: act })
            })
                .then(res => res.json().then(data => ({ ok: res.ok, status: res.status, data })))
                .then(({ ok, data }) => {
                    if (ovCamRelayMsg) {
                        ovCamRelayMsg.textContent = ok
                            ? `✅ Підвал (${act.toUpperCase()})`
                            : `⚠️ ${(data && (data.error || data.response)) || 'Помилка реле'}`;
                    }
                })
                .catch(err => {
                    if (ovCamRelayMsg) ovCamRelayMsg.textContent = `⚠️ ${err.message}`;
                })
                .finally(() => {
                    btnOvCamBasementTest.disabled = false;
                });
        });
    }

    // --- ACCESSIBILITY: Клавіатурна активація Enter/Space для елементів role="button" та синхронізація aria-selected ---
    document.querySelectorAll('[role="button"]').forEach(el => {
        if (el.tagName === 'BUTTON' || el.tagName === 'A') return;
        if (!el.hasAttribute('tabindex')) el.setAttribute('tabindex', '0');
        el.addEventListener('keydown', (e) => {
            if (e.key === 'Enter' || e.key === ' ') {
                e.preventDefault();
                el.click();
            }
        });
    });

    const allTabButtons = document.querySelectorAll('.tab-btn, .mobile-nav-btn');
    allTabButtons.forEach(btn => {
        btn.addEventListener('click', () => {
            const target = btn.getAttribute('data-tab');
            if (!target) return;
            allTabButtons.forEach(b => {
                const isActive = (b.getAttribute('data-tab') === target);
                b.setAttribute('aria-selected', isActive ? 'true' : 'false');
            });
        });
    });

    function escapeHtml(text) {
        if (!text) return '';
        return String(text)
            .replace(/&/g, '&amp;')
            .replace(/</g, '&lt;')
            .replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;')
            .replace(/'/g, '&#039;');
    }
});

