/**
 * TIDA Lead Manager - Simplified & Decluttered Dashboard Logic
 */

document.addEventListener('DOMContentLoaded', () => {
  // Application State
  const state = {
    leads: [],
    totalLeads: 0,
    currentPage: 1,
    limit: 25,
    totalPages: 1,
    search: '',
    stage: 'all',
    callStatus: 'new', // Default to 'new' (Uncalled Numbers) as requested!
    source: 'all',
    hasPaid: false,
    paymentStatus: 'all',
    datePreset: 'all',
    startDate: '',
    endDate: '',
    city: '',
    center: '',
    centers: [],
    school: '',
    schools: [],
    program: '',
    salesPerson: '',
    salesPersons: [],
    organisation: 'all',
    selectedLead: null,
    selectedLeadIds: new Set(),
    notifications: [],
    notifDateFilter: 'today',
    notificationsMuted: localStorage.getItem('tida_notifications_muted') === 'true',
    soundEnabled: localStorage.getItem('tida_notifications_muted') !== 'true',
    audioCtx: null
  };

  // Authentication Elements & State
  const loginContainer = document.getElementById('login-container');
  const appContainer = document.getElementById('app-container');
  const loginForm = document.getElementById('login-form');
  const loginEmailInput = document.getElementById('login-email');
  const loginPasswordInput = document.getElementById('login-password');
  const togglePasswordBtn = document.getElementById('toggle-password-btn');
  const loginSubmitBtn = document.getElementById('login-submit-btn');
  const loginBtnText = document.getElementById('login-btn-text');
  const loginSpinner = document.getElementById('login-spinner');
  const loginErrorAlert = document.getElementById('login-error-alert');
  const loginErrorText = document.getElementById('login-error-text');
  const headerUserEmail = document.getElementById('header-user-email');
  const userAvatarBadge = document.getElementById('user-avatar-badge');
  const logoutBtn = document.getElementById('logout-btn');

  function showLoginScreen(errMsg = '') {
    if (appContainer) appContainer.style.display = 'none';
    if (loginContainer) loginContainer.style.display = 'flex';
    if (errMsg && loginErrorAlert && loginErrorText) {
      loginErrorText.textContent = errMsg;
      loginErrorAlert.style.display = 'flex';
    } else if (loginErrorAlert) {
      loginErrorAlert.style.display = 'none';
    }
  }

  function showAppScreen(user) {
    if (loginContainer) loginContainer.style.display = 'none';
    if (appContainer) appContainer.style.display = 'block';
    state.user = user;
    const roleLower = (user && user.role ? user.role.toLowerCase() : '');
    const isSuperAdmin = Boolean((user && user.is_super_admin) || roleLower === 'super admin' || roleLower === 'supar admin' || roleLower === 'super_admin');
    const isAdmin = isSuperAdmin || (roleLower === 'admin');

    if (headerUserEmail && user) {
      const displayName = user.name || user.sales_person_name || user.email;
      const roleLabel = isSuperAdmin ? 'Super Admin' : (isAdmin ? 'Admin' : 'Team');
      headerUserEmail.textContent = `${displayName} (${roleLabel})`;
      headerUserEmail.style.display = 'inline';
    }
    if (userAvatarBadge && user) {
      userAvatarBadge.title = `Logged in as ${user.email} (${user.role || 'Sales Person'})`;
    }

    // Role-Based UI Controls Visibility
    document.querySelectorAll('.admin-only-item, #user-mgmt-menu-btn').forEach(el => {
      el.style.display = isAdmin ? '' : 'none';
    });

    // Only Super Admin can create Admin accounts in Settings modal
    const adminRoleRadioLabel = document.getElementById('new-user-role-admin-label');
    if (adminRoleRadioLabel) {
      adminRoleRadioLabel.style.display = isSuperAdmin ? 'inline-flex' : 'none';
    }

    const importSheetBtn = document.getElementById('import-sheet-btn');
    if (importSheetBtn) {
      importSheetBtn.style.display = isAdmin ? '' : 'none';
    }

    // Super Admin Dedicated View vs Lead Dashboard
    const saView = document.getElementById('super-admin-view');
    const mainContentEl = document.querySelector('main.main-content');
    const saSwitchBtn = document.getElementById('super-admin-switch-btn');
    const saOrgFilterBox = document.getElementById('sa-org-filter-box');
    if (isSuperAdmin) {
      if (saSwitchBtn) {
        saSwitchBtn.style.display = '';
        saSwitchBtn.innerHTML = '<span>📊 Lead Dashboard</span>';
      }
      if (saOrgFilterBox) saOrgFilterBox.style.display = '';
      if (saView) saView.style.display = 'block';
      if (mainContentEl) mainContentEl.style.display = 'none';
      if (typeof loadSuperAdminUsers === 'function') loadSuperAdminUsers();
      if (typeof loadOrganisationsDropdown === 'function') loadOrganisationsDropdown();
    } else {
      if (saSwitchBtn) saSwitchBtn.style.display = 'none';
      if (saOrgFilterBox) saOrgFilterBox.style.display = 'none';
      if (saView) saView.style.display = 'none';
      if (mainContentEl) mainContentEl.style.display = 'block';
    }

    // If Sales Person (Team): lock the filter to their assigned leads
    if (!isAdmin && user && user.sales_person_name) {
      state.salesPerson = user.sales_person_name;
      if (filterSalesPerson) {
        filterSalesPerson.value = user.sales_person_name;
        filterSalesPerson.disabled = true;
        filterSalesPerson.title = `Locked to your assigned leads: ${user.sales_person_name}`;
      }
    } else {
      if (filterSalesPerson) {
        filterSalesPerson.disabled = false;
      }
    }
  }

  // Central Authenticated Fetch Wrapper
  async function apiFetch(url, options = {}) {
    const token = localStorage.getItem('tida_auth_token');
    const headers = options.headers ? { ...options.headers } : {};
    if (token) {
      headers['Authorization'] = `Bearer ${token}`;
    }
    const config = {
      ...options,
      headers
    };

    const res = await fetch(url, config);
    if (res.status === 401) {
      // Do NOT log out callers during background polling!
      const isBackgroundPoll = url.includes('/api/stats') || url.includes('/api/notifications');
      if (isBackgroundPoll) {
        console.warn('Background request returned 401, ignoring auto-logout during active calling:', url);
        return res;
      }
      localStorage.removeItem('tida_auth_token');
      localStorage.removeItem('tida_auth_login_time');
      showLoginScreen('Your session has expired. Please log in again.');
      throw new Error('Unauthorized');
    }
    return res;
  }

  // Password toggle
  if (togglePasswordBtn && loginPasswordInput) {
    togglePasswordBtn.addEventListener('click', () => {
      const isPwd = loginPasswordInput.type === 'password';
      loginPasswordInput.type = isPwd ? 'text' : 'password';
    });
  }

  // Login form submission
  if (loginForm) {
    loginForm.addEventListener('submit', async (e) => {
      e.preventDefault();
      const email = (loginEmailInput ? loginEmailInput.value : '').trim();
      const password = (loginPasswordInput ? loginPasswordInput.value : '').trim();

      if (!email || !password) {
        if (loginErrorAlert && loginErrorText) {
          loginErrorText.textContent = 'Please enter both email and password.';
          loginErrorAlert.style.display = 'flex';
        }
        return;
      }

      if (loginSubmitBtn) loginSubmitBtn.disabled = true;
      if (loginBtnText) loginBtnText.style.display = 'none';
      if (loginSpinner) loginSpinner.style.display = 'block';
      if (loginErrorAlert) loginErrorAlert.style.display = 'none';

      try {
        const res = await fetch('/api/auth/login', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ email, password })
        });
        const data = await res.json();

        if (res.ok && data.success && data.token) {
          localStorage.setItem('tida_auth_token', data.token);
          localStorage.setItem('tida_auth_login_time', Date.now().toString());
          showAppScreen(data.user);
          boot();
        } else {
          if (loginErrorAlert && loginErrorText) {
            loginErrorText.textContent = data.error || 'Invalid email or password.';
            loginErrorAlert.style.display = 'flex';
          }
        }
      } catch (err) {
        if (loginErrorAlert && loginErrorText) {
          loginErrorText.textContent = 'Network or server error. Please try again.';
          loginErrorAlert.style.display = 'flex';
        }
      } finally {
        if (loginSubmitBtn) loginSubmitBtn.disabled = false;
        if (loginBtnText) loginBtnText.style.display = 'inline';
        if (loginSpinner) loginSpinner.style.display = 'none';
      }
    });
  }

  // Logout button
  if (logoutBtn) {
    logoutBtn.addEventListener('click', async () => {
      const token = localStorage.getItem('tida_auth_token');
      try {
        await fetch('/api/auth/logout', {
          method: 'POST',
          headers: {
            'Authorization': `Bearer ${token}`
          }
        });
      } catch (e) {
        // Ignore logout errors
      }
      localStorage.removeItem('tida_auth_token');
      localStorage.removeItem('tida_auth_login_time');
      if (loginPasswordInput) loginPasswordInput.value = '';
      showLoginScreen('You have been logged out.');
    });
  }

  // Check auth on load
  async function checkAuthAndInit() {
    const token = localStorage.getItem('tida_auth_token');
    const loginTime = parseInt(localStorage.getItem('tida_auth_login_time') || '0', 10);
    const THIRTY_DAYS = 30 * 24 * 60 * 60 * 1000;

    if (!token) {
      showLoginScreen();
      return;
    }

    // Enforce 30-day session expiration
    if (loginTime && (Date.now() - loginTime > THIRTY_DAYS)) {
      localStorage.removeItem('tida_auth_token');
      localStorage.removeItem('tida_auth_login_time');
      showLoginScreen('Your session has expired. Please log in again.');
      return;
    }

    try {
      const res = await fetch('/api/auth/me', {
        headers: {
          'Authorization': `Bearer ${token}`
        }
      });
      if (res.ok) {
        const data = await res.json();
        if (data.authenticated) {
          showAppScreen(data.user);
          boot();
          return;
        }
      }
    } catch (e) {
      console.warn("Auth check failed:", e);
    }

    localStorage.removeItem('tida_auth_token');
    localStorage.removeItem('tida_auth_login_time');
    showLoginScreen();
  }

  // DOM Elements
  const globalSearch = document.getElementById('global-search');
  const clearSearchBtn = document.getElementById('clear-search-btn');
  const syncGsheetBtn = document.getElementById('sync-gsheet-btn');
  const notifToggleBtn = document.getElementById('notif-toggle-btn');
  const notifBadge = document.getElementById('notif-badge');

  // Tools Menu
  const toolsMenuBtn = document.getElementById('tools-menu-btn');
  const toolsDropdownWrapper = toolsMenuBtn ? toolsMenuBtn.parentElement : null;
  const exportExcelBtn = document.getElementById('export-excel-btn');
  const btnDownloadFilteredExcel = document.getElementById('btn-download-filtered-excel');
  const btnClearAllFilters = document.getElementById('btn-clear-all-filters');
  const viewEditsBtn = document.getElementById('view-edits-btn');
  const gsheetSetupBtn = document.getElementById('gsheet-setup-btn');

  // Segment Tabs (New Numbers vs Completed Numbers vs All)
  const btnTabNew = document.getElementById('btn-tab-new');
  const btnTabCompleted = document.getElementById('btn-tab-completed');
  const btnTabAll = document.getElementById('btn-tab-all');
  const badgeUncalled = document.getElementById('badge-uncalled');
  const badgeCompleted = document.getElementById('badge-completed');
  const badgeAll = document.getElementById('badge-all');

  // Metrics Strip
  const metricUncalled = document.getElementById('metric-uncalled');
  const metricFollowup = document.getElementById('metric-followup');
  const metricDnp = document.getElementById('metric-dnp');
  const metricDemos = document.getElementById('metric-demos');
  const metricEnrolled = document.getElementById('metric-enrolled');
  const metricRevenue = document.getElementById('metric-revenue');

  // Filter Bar
  const stageChipsContainer = document.getElementById('stage-chips-container');
  const filterSalesPerson = document.getElementById('filter-sales-person');
  const filterStage = document.getElementById('filter-stage');
  const filterSource = document.getElementById('filter-source');
  const schoolFilterContainer = document.getElementById('school-filter-container');
  const filterSchool = document.getElementById('filter-school');
  const centerFilterContainer = document.getElementById('center-filter-container');
  const filterCenter = document.getElementById('filter-center');
  const filterDatePreset = document.getElementById('filter-date-preset');
  const customDateBox = document.getElementById('custom-date-box');
  const filterDateFrom = document.getElementById('filter-date-from');
  const filterDateTo = document.getElementById('filter-date-to');
  const applyCustomDateBtn = document.getElementById('apply-custom-date-btn');
  const clearCustomDateBtn = document.getElementById('clear-custom-date-btn');
  const filterCity = document.getElementById('filter-city');
  const filterProgram = document.getElementById('filter-program');
  const itemsPerPage = document.getElementById('items-per-page');

  // Table & Pagination
  const tableModeTitle = document.getElementById('table-mode-title');
  const tableCountText = document.getElementById('table-count-text');
  const leadsTbody = document.getElementById('leads-tbody');
  const paginationInfo = document.getElementById('pagination-info');
  const prevPageBtn = document.getElementById('prev-page-btn');
  const nextPageBtn = document.getElementById('next-page-btn');
  const currentPageBadge = document.getElementById('current-page-badge');

  // Bulk Actions
  const bulkAssignBar = document.getElementById('bulk-assign-bar');
  const bulkSelectedCount = document.getElementById('bulk-selected-count');
  const bulkAssignSalesPerson = document.getElementById('bulk-assign-sales-person');
  const bulkAssignBtn = document.getElementById('bulk-assign-btn');
  const bulkCancelBtn = document.getElementById('bulk-cancel-btn');
  const selectAllLeads = document.getElementById('select-all-leads');

  // Modals
  const leadModal = document.getElementById('lead-modal');
  const modalCloseBtn = document.getElementById('modal-close-btn');
  const modalCancelBtn = document.getElementById('modal-cancel-btn');
  const leadUpdateForm = document.getElementById('lead-update-form');
  const modalLeadId = document.getElementById('modal-lead-id');
  const modalLeadName = document.getElementById('modal-lead-name');
  const modalLeadCurrentStage = document.getElementById('modal-lead-current-stage');
  const modalLeadPhone = document.getElementById('modal-lead-phone');
  const modalLeadCity = document.getElementById('modal-lead-city');
  const modalLeadEmail = document.getElementById('modal-lead-email');
  const modalLeadProgram = document.getElementById('modal-lead-program');
  const modalLeadSlot = document.getElementById('modal-lead-slot');
  const modalLeadSalesPerson = document.getElementById('modal-lead-sales-person');
  const modalLeadSource = document.getElementById('modal-lead-source');
  const modalLeadCenter = document.getElementById('modal-lead-center');
  const modalLeadPackage = document.getElementById('modal-lead-package');
  const infoItemCenter = document.getElementById('info-item-center');
  const infoItemPackage = document.getElementById('info-item-package');
  const modalLeadStatusDate = document.getElementById('modal-lead-status-date');
  const infoItemStatusDate = document.getElementById('info-item-status-date');
  const formSalesPerson = document.getElementById('form-sales-person');
  const modalCallBtn = document.getElementById('modal-call-btn');
  const modalWaBtn = document.getElementById('modal-wa-btn');
  const modalExistingRemarks = document.getElementById('modal-existing-remarks');

  // Form Fields & Dynamic Sections
  const formLeadStage = document.getElementById('form-lead-stage');
  const formStatusDate = document.getElementById('form-status-date');
  const autoCapturedDateBadge = document.getElementById('auto-captured-date-badge');
  const autoCapturedDateText = document.getElementById('auto-captured-date-text');
  const dateCapturedIndicator = document.getElementById('date-captured-indicator');
  const sectionDnp = document.getElementById('section-dnp');
  const sectionFollowUp = document.getElementById('section-follow-up');
  const sectionDemoBooked = document.getElementById('section-demo-booked');
  const sectionEnrolled = document.getElementById('section-enrolled');
  const dnpTimeInput = document.getElementById('dnp-time');
  const followupDatetimeInput = document.getElementById('followup-datetime');
  const demoDatetimeInput = document.getElementById('demo-datetime');
  const enrolledPackageInput = document.getElementById('enrolled-package');
  const amountPaidInput = document.getElementById('amount-paid');
  if (amountPaidInput) {
    amountPaidInput.setAttribute('step', 'any');
  }
  const callerNotesInput = document.getElementById('caller-notes');

  function getTodayIST() {
    try {
      const now = new Date();
      return new Intl.DateTimeFormat('en-CA', {
        timeZone: 'Asia/Kolkata',
        year: 'numeric',
        month: '2-digit',
        day: '2-digit'
      }).format(now);
    } catch (e) {
      return new Date().toISOString().slice(0, 10);
    }
  }

  // Drawer & Reminder Filters
  const notifDrawer = document.getElementById('notif-drawer');
  const closeDrawerBtn = document.getElementById('close-drawer-btn');
  const notifList = document.getElementById('notif-list');
  const soundToggle = document.getElementById('sound-toggle');
  const notifDrawerBackdrop = document.getElementById('notif-drawer-backdrop');
  const notifSearchInput = document.getElementById('notif-search-input');
  const notifSearchClear = document.getElementById('notif-search-clear');
  const notifFilterSales = document.getElementById('notif-filter-sales');
  const notifFilterStatus = document.getElementById('notif-filter-status');
  const notifFilterCount = document.getElementById('notif-filter-count');
  const notifResetFiltersBtn = document.getElementById('notif-reset-filters-btn');

  // Secondary Modals
  const editsModal = document.getElementById('edits-modal');
  const editsModalCloseBtn = document.getElementById('edits-modal-close-btn');
  const editsTbody = document.getElementById('edits-tbody');
  const gsheetModal = document.getElementById('gsheet-modal');
  const gsheetModalCloseBtn = document.getElementById('gsheet-modal-close-btn');
  const webhookUrlInput = document.getElementById('webhook-url-input');

  // Add Lead Modal Elements (Manual 1 by 1 Entry)
  const addLeadBtn = document.getElementById('add-lead-btn');
  const addLeadMenuBtn = document.getElementById('add-lead-menu-btn');
  const addLeadModal = document.getElementById('add-lead-modal');
  const addLeadModalCloseBtn = document.getElementById('add-lead-modal-close-btn');
  const addLeadCancelBtn = document.getElementById('add-lead-cancel-btn');
  const addLeadForm = document.getElementById('add-lead-form');
  const addLeadSubmitBtn = document.getElementById('add-lead-submit-btn');
  const addLeadSubmitText = document.getElementById('add-lead-submit-text');
  const addLeadSpinner = document.getElementById('add-lead-spinner');

  const newLeadName = document.getElementById('new-lead-name');
  const newLeadPhone = document.getElementById('new-lead-phone');
  const newLeadCity = document.getElementById('new-lead-city');
  const newLeadEmail = document.getElementById('new-lead-email');
  const newLeadProgram = document.getElementById('new-lead-program');
  const newLeadPackage = document.getElementById('new-lead-package');
  const newLeadAssigned = document.getElementById('new-lead-assigned');
  const newLeadCenter = document.getElementById('new-lead-center');
  const newLeadStage = document.getElementById('new-lead-stage');
  const newLeadAmount = document.getElementById('new-lead-amount');
  const newLeadCategory = document.getElementById('new-lead-category');
  const newLeadScheduledTime = document.getElementById('new-lead-scheduled-time');
  const newLeadRemarks = document.getElementById('new-lead-remarks');

  // Import Leads Pop up Modal Elements
  const importSheetBtn = document.getElementById('import-sheet-btn');
  const importSheetMenuBtn = document.getElementById('import-sheet-menu-btn');
  const importModal = document.getElementById('import-modal');
  const importModalCloseBtn = document.getElementById('import-modal-close-btn');
  const uploadCsvTriggerBtn = document.getElementById('upload-csv-trigger-btn');
  const csvFileInput = document.getElementById('csv-file-input');
  const fileSelectionContainer = document.getElementById('file-selection-container');
  const selectedFileName = document.getElementById('selected-file-name');
  const selectedFileSize = document.getElementById('selected-file-size');
  const confirmImportBtn = document.getElementById('confirm-import-btn');
  const confirmImportText = document.getElementById('confirm-import-text');

  // Import Modal Progress Elements
  const importModalProgressContainer = document.getElementById('import-modal-progress-container');
  const importModalProgressLabel = document.getElementById('import-modal-progress-label');
  const importModalProgressPct = document.getElementById('import-modal-progress-pct');
  const importModalProgressBar = document.getElementById('import-modal-progress-bar');
  const importModalProgressDetail = document.getElementById('import-modal-progress-detail');
  const importModalViewHistoryBtn = document.getElementById('import-modal-view-history-btn');

  // Data Import Status & History Modal Elements
  const importHistoryMenuBtn = document.getElementById('import-history-menu-btn');
  const importHistoryModal = document.getElementById('import-history-modal');
  const importHistoryModalCloseBtn = document.getElementById('import-history-modal-close-btn');
  const btnRefreshImportStatus = document.getElementById('btn-refresh-import-status');
  const btnOpenNewImportFromHistory = document.getElementById('btn-open-new-import-from-history');
  const importHistoryTbody = document.getElementById('import-history-tbody');
  const liveImportBadge = document.getElementById('live-import-badge');
  const liveImportLabel = document.getElementById('live-import-label');
  const liveImportPct = document.getElementById('live-import-pct');
  const liveImportProgressBar = document.getElementById('live-import-progress-bar');
  const liveImportFile = document.getElementById('live-import-file');
  const liveImportCat = document.getElementById('live-import-cat');
  const liveImportTotal = document.getElementById('live-import-total');
  const liveImportImported = document.getElementById('live-import-imported');
  const liveImportSkipped = document.getElementById('live-import-skipped');

  // Web Audio Chime
  function playNotificationChime() {
    if (state.notificationsMuted || !state.soundEnabled) return;
    try {
      if (!state.audioCtx) {
        state.audioCtx = new (window.AudioContext || window.webkitAudioContext)();
      }
      if (state.audioCtx.state === 'suspended') {
        state.audioCtx.resume();
      }
      const now = state.audioCtx.currentTime;
      const osc1 = state.audioCtx.createOscillator();
      const gainNode = state.audioCtx.createGain();

      osc1.type = 'sine';
      osc1.frequency.setValueAtTime(587.33, now);
      osc1.frequency.exponentialRampToValueAtTime(880, now + 0.15);

      gainNode.gain.setValueAtTime(0.18, now);
      gainNode.gain.exponentialRampToValueAtTime(0.001, now + 0.5);

      osc1.connect(gainNode);
      gainNode.connect(state.audioCtx.destination);
      osc1.start(now);
      osc1.stop(now + 0.5);
    } catch (e) {
      console.warn("Audio chime failed:", e);
    }
  }

  // Toast
  function showToast(message, type = 'info') {
    const container = document.getElementById('toast-container');
    const toast = document.createElement('div');
    toast.className = `toast ${type}`;
    toast.innerHTML = `<span>${message}</span>`;
    container.appendChild(toast);
    setTimeout(() => {
      toast.style.opacity = '0';
      toast.style.transition = 'opacity 0.3s ease';
      setTimeout(() => toast.remove(), 300);
    }, 3500);
  }

  // Helpers
  function formatProgram(prog) {
    if (!prog) return { name: 'Fitness Training', badgeClass: '' };
    const lower = prog.toLowerCase();
    if (lower.includes('personal') || lower.includes('strength')) {
      return { name: 'Strength & Fat Loss', badgeClass: '' };
    }
    if (lower.includes('yoga')) {
      return { name: 'Yoga', badgeClass: 'yoga' };
    }
    if (lower.includes('mma') || lower.includes('kickboxing')) {
      return { name: 'MMA / Kickboxing', badgeClass: 'mma' };
    }
    if (lower.includes('zumba')) {
      return { name: 'Zumba', badgeClass: 'zumba' };
    }
    return { name: prog.replace(/_/g, ' '), badgeClass: '' };
  }

  function formatSlot(slot) {
    if (!slot) return { label: 'Anytime', icon: '⏱️' };
    const s = slot.toLowerCase();
    if (s.includes('morning')) return { label: 'Morning', icon: '🌅' };
    if (s.includes('evening')) return { label: 'Evening', icon: '🌆' };
    if (s.includes('mid') || s.includes('afternoon')) return { label: 'Afternoon', icon: '☀️' };
    return { label: slot, icon: '⏱️' };
  }

  function cleanPhone(phone) {
    if (!phone) return '';
    return phone.replace(/^p:/i, '').replace(/[^0-9+]/g, '');
  }

  function formatWaPhone(phone) {
    if (!phone) return '';
    let p = phone.replace(/^p:/i, '').replace(/[^0-9]/g, '');
    if (p.length === 10) return '91' + p;
    if (p.length === 11 && p.startsWith('0')) return '91' + p.slice(1);
    return p;
  }

  function stripCountryCode(phone) {
    if (!phone) return '';
    let digits = String(phone).replace(/^p:/i, '').replace(/[^0-9]/g, '');
    if (digits.length === 12 && digits.startsWith('91')) {
      return digits.slice(2);
    }
    if (digits.length === 11 && digits.startsWith('0')) {
      return digits.slice(1);
    }
    if (digits.length > 10 && digits.startsWith('91')) {
      return digits.slice(2);
    }
    return digits;
  }

  function formatDisplayDate(dateStr) {
    if (!dateStr) return '';
    try {
      const s = String(dateStr).trim();
      if (!s) return '';
      // Fix any legacy 2027-01-14 anomaly
      if (s.startsWith('2027-01-14')) {
        return '14 Oct 2026';
      }
      // YYYY-MM-DD format (with or without time)
      if (/^\d{4}-\d{2}-\d{2}/.test(s)) {
        const parts = s.slice(0, 10).split('-');
        const y = parseInt(parts[0], 10);
        const m = parseInt(parts[1], 10) - 1;
        const d = parseInt(parts[2], 10);
        const dt = new Date(y, m, d);
        if (!isNaN(dt.getTime())) {
          return dt.toLocaleDateString('en-IN', {
            day: '2-digit',
            month: 'short',
            year: 'numeric',
            timeZone: 'Asia/Kolkata'
          });
        }
      }
      // Indian DD-MM-YYYY or DD/MM/YYYY
      if (/^(\d{1,2})[-/](\d{1,2})[-/](\d{2,4})/.test(s)) {
        const m = s.match(/^(\d{1,2})[-/](\d{1,2})[-/](\d{2,4})/);
        const day = parseInt(m[1], 10);
        const month = parseInt(m[2], 10) - 1;
        let year = parseInt(m[3], 10);
        if (year < 100) year += 2000;
        const dt = new Date(year, month, day);
        if (!isNaN(dt.getTime())) {
          return dt.toLocaleDateString('en-IN', {
            day: '2-digit',
            month: 'short',
            year: 'numeric',
            timeZone: 'Asia/Kolkata'
          });
        }
      }
      // ISO Date
      const dt = new Date(s);
      if (!isNaN(dt.getTime())) {
        return dt.toLocaleDateString('en-IN', {
          day: '2-digit',
          month: 'short',
          year: 'numeric',
          timeZone: 'Asia/Kolkata'
        });
      }
      return s;
    } catch {
      return dateStr;
    }
  }

  function getInitials(name) {
    if (!name) return 'L';
    const parts = name.trim().split(/\s+/);
    if (parts.length >= 2) return (parts[0][0] + parts[1][0]).toUpperCase();
    return name.slice(0, 2).toUpperCase();
  }

  // Set View Mode (New Numbers vs Completed Numbers vs All)
  function setViewMode(mode) {
    state.hasPaid = false;
    state.paymentStatus = 'all';
    state.callStatus = mode;
    state.currentPage = 1;

    [btnTabNew, btnTabCompleted, btnTabAll].forEach(b => b.classList.remove('active'));

    if (mode === 'new') {
      btnTabNew.classList.add('active');
      tableModeTitle.textContent = 'New Numbers (Uncalled Leads)';
      stageChipsContainer.style.display = 'none';
      state.stage = 'all';
    } else if (mode === 'completed') {
      btnTabCompleted.classList.add('active');
      tableModeTitle.textContent = 'Completed Numbers (Called Leads)';
      stageChipsContainer.style.display = 'flex';
    } else {
      btnTabAll.classList.add('active');
      tableModeTitle.textContent = 'All Numbers (Entire Database)';
      stageChipsContainer.style.display = 'flex';
    }

    fetchLeads();
  }

  btnTabNew.addEventListener('click', () => {
    clearActiveMetricCards();
    setViewMode('new');
  });
  btnTabCompleted.addEventListener('click', () => {
    clearActiveMetricCards();
    setViewMode('completed');
  });
  btnTabAll.addEventListener('click', () => {
    clearActiveMetricCards();
    setViewMode('all');
  });

  // ==========================================================================
  // Metric KPI Cards Click Handler (Click to Filter Data)
  // ==========================================================================
  const metricCardPending = document.getElementById('metric-card-pending');
  const metricCardFollowup = document.getElementById('metric-card-followup');
  const metricCardDnp = document.getElementById('metric-card-dnp');
  const metricCardDemos = document.getElementById('metric-card-demos');
  const metricCardEnrolled = document.getElementById('metric-card-enrolled');
  const metricCardRevenue = document.getElementById('metric-card-revenue');

  const allMetricCards = [
    metricCardPending,
    metricCardFollowup,
    metricCardDnp,
    metricCardDemos,
    metricCardEnrolled,
    metricCardRevenue
  ];

  let currentActiveMetric = null;

  function clearActiveMetricCards() {
    allMetricCards.forEach(c => {
      if (c) c.classList.remove('active-kpi-card');
    });
    currentActiveMetric = null;
  }

  function activateStageChip(stageValue) {
    document.querySelectorAll('.chip-btn').forEach(c => {
      const match = c.getAttribute('data-stage') === stageValue;
      c.classList.toggle('active', match);
    });
    if (filterStage) {
      filterStage.value = stageValue || 'all';
    }
  }

  function handleMetricCardClick(metricType) {
    // If clicking already active card, toggle off back to All Numbers
    if (currentActiveMetric === metricType) {
      clearActiveMetricCards();
      activateStageChip('all');
      setViewMode('all');
      return;
    }

    clearActiveMetricCards();
    state.paymentStatus = 'all';
    currentActiveMetric = metricType;

    if (metricType === 'pending') {
      state.hasPaid = false;
      if (metricCardPending) metricCardPending.classList.add('active-kpi-card');
      setViewMode('new');
    } else if (metricType === 'followup') {
      state.hasPaid = false;
      if (metricCardFollowup) metricCardFollowup.classList.add('active-kpi-card');
      state.callStatus = 'completed';
      state.stage = 'Follow Up';
      state.currentPage = 1;
      [btnTabNew, btnTabCompleted, btnTabAll].forEach(b => b.classList.remove('active'));
      btnTabCompleted.classList.add('active');
      tableModeTitle.textContent = 'Follow-Up Callbacks';
      stageChipsContainer.style.display = 'flex';
      activateStageChip('Follow Up');
      fetchLeads();
    } else if (metricType === 'dnp') {
      state.hasPaid = false;
      if (metricCardDnp) metricCardDnp.classList.add('active-kpi-card');
      state.callStatus = 'completed';
      state.stage = 'DNP';
      state.currentPage = 1;
      [btnTabNew, btnTabCompleted, btnTabAll].forEach(b => b.classList.remove('active'));
      btnTabCompleted.classList.add('active');
      tableModeTitle.textContent = 'DNP (Did Not Pick) Callbacks';
      stageChipsContainer.style.display = 'flex';
      activateStageChip('DNP');
      fetchLeads();
    } else if (metricType === 'demos') {
      state.hasPaid = false;
      if (metricCardDemos) metricCardDemos.classList.add('active-kpi-card');
      state.callStatus = 'completed';
      state.stage = 'Visit Schedule';
      state.currentPage = 1;
      [btnTabNew, btnTabCompleted, btnTabAll].forEach(b => b.classList.remove('active'));
      btnTabCompleted.classList.add('active');
      tableModeTitle.textContent = 'Demo Sessions Booked';
      stageChipsContainer.style.display = 'flex';
      activateStageChip('Visit Schedule');
      fetchLeads();
    } else if (metricType === 'enrolled') {
      state.hasPaid = false;
      if (metricCardEnrolled) metricCardEnrolled.classList.add('active-kpi-card');
      state.callStatus = 'completed';
      state.stage = 'Enrolled';
      state.currentPage = 1;
      [btnTabNew, btnTabCompleted, btnTabAll].forEach(b => b.classList.remove('active'));
      btnTabCompleted.classList.add('active');
      tableModeTitle.textContent = 'Enrolled Members';
      stageChipsContainer.style.display = 'flex';
      activateStageChip('Enrolled');
      fetchLeads();
    } else if (metricType === 'revenue') {
      state.hasPaid = true;
      if (metricCardRevenue) metricCardRevenue.classList.add('active-kpi-card');
      state.callStatus = 'all';
      state.stage = 'all';
      state.currentPage = 1;
      [btnTabNew, btnTabCompleted, btnTabAll].forEach(b => b.classList.remove('active'));
      btnTabAll.classList.add('active');
      tableModeTitle.textContent = 'Revenue Collected Members';
      stageChipsContainer.style.display = 'flex';
      activateStageChip('all');
      fetchLeads();
    }
  }

  if (metricCardPending) metricCardPending.addEventListener('click', () => handleMetricCardClick('pending'));
  if (metricCardFollowup) metricCardFollowup.addEventListener('click', () => handleMetricCardClick('followup'));
  if (metricCardDnp) metricCardDnp.addEventListener('click', () => handleMetricCardClick('dnp'));
  if (metricCardDemos) metricCardDemos.addEventListener('click', () => handleMetricCardClick('demos'));
  if (metricCardEnrolled) metricCardEnrolled.addEventListener('click', () => handleMetricCardClick('enrolled'));
  if (metricCardRevenue) metricCardRevenue.addEventListener('click', () => handleMetricCardClick('revenue'));

  // Stage Chips Filter (for Completed and All)
  document.querySelectorAll('.chip-btn').forEach(chip => {
    chip.addEventListener('click', () => {
      document.querySelectorAll('.chip-btn').forEach(c => c.classList.remove('active'));
      chip.classList.add('active');
      state.hasPaid = false;
      state.stage = chip.getAttribute('data-stage');
      state.currentPage = 1;
      if (filterStage) filterStage.value = state.stage || 'all';
      clearActiveMetricCards();
      const st = state.stage;
      if (st === 'Follow Up' && metricCardFollowup) metricCardFollowup.classList.add('active-kpi-card');
      else if (st === 'DNP' && metricCardDnp) metricCardDnp.classList.add('active-kpi-card');
      else if (st === 'Visit Schedule' && metricCardDemos) metricCardDemos.classList.add('active-kpi-card');
      else if (st === 'Enrolled' && metricCardEnrolled) metricCardEnrolled.classList.add('active-kpi-card');
      fetchLeads();
    });
  });

  // Main Lead Stage Filter Dropdown
  if (filterStage) {
    filterStage.addEventListener('change', () => {
      const val = filterStage.value;
      state.stage = val;
      state.currentPage = 1;
      clearActiveMetricCards();
      if (val !== 'all' && state.callStatus === 'new' && val !== 'New Lead') {
        // Automatically switch view mode to all so the caller immediately sees their chosen stage!
        setViewMode('all');
      }
      activateStageChip(val);
      if (val === 'Follow Up' && metricCardFollowup) metricCardFollowup.classList.add('active-kpi-card');
      else if (val === 'DNP' && metricCardDnp) metricCardDnp.classList.add('active-kpi-card');
      else if (val === 'Visit Schedule' && metricCardDemos) metricCardDemos.classList.add('active-kpi-card');
      else if (val === 'Enrolled' && metricCardEnrolled) metricCardEnrolled.classList.add('active-kpi-card');
      fetchLeads();
      fetchStats();
    });
  }

  // ==========================================================================
  // Theme Management (Dark & White Theme with Tools Adjustment)
  // ==========================================================================
  const toolThemeLightBtn = document.getElementById('tool-theme-light');
  const toolThemeDarkBtn = document.getElementById('tool-theme-dark');
  const headerThemeToggleBtn = document.getElementById('header-theme-toggle-btn');
  const headerThemeIcon = document.getElementById('header-theme-icon');

  function applyTheme(themeName) {
    const isDark = (themeName === 'dark');
    if (isDark) {
      document.documentElement.setAttribute('data-theme', 'dark');
      localStorage.setItem('tida_theme', 'dark');
      if (toolThemeDarkBtn) toolThemeDarkBtn.classList.add('active');
      if (toolThemeLightBtn) toolThemeLightBtn.classList.remove('active');
      if (headerThemeIcon) headerThemeIcon.textContent = '☀️';
      if (headerThemeToggleBtn) headerThemeToggleBtn.setAttribute('title', 'Switch to White Theme');
    } else {
      document.documentElement.removeAttribute('data-theme');
      localStorage.setItem('tida_theme', 'light');
      if (toolThemeLightBtn) toolThemeLightBtn.classList.add('active');
      if (toolThemeDarkBtn) toolThemeDarkBtn.classList.remove('active');
      if (headerThemeIcon) headerThemeIcon.textContent = '🌙';
      if (headerThemeToggleBtn) headerThemeToggleBtn.setAttribute('title', 'Switch to Dark Theme');
    }
  }

  // Initialize theme from storage
  const savedTheme = localStorage.getItem('tida_theme') || 'light';
  applyTheme(savedTheme);

  if (toolThemeLightBtn) {
    toolThemeLightBtn.addEventListener('click', () => {
      applyTheme('light');
      showToast('Switched to White / Light Theme', 'info');
    });
  }

  if (toolThemeDarkBtn) {
    toolThemeDarkBtn.addEventListener('click', () => {
      applyTheme('dark');
      showToast('Switched to Dark Theme', 'info');
    });
  }

  if (headerThemeToggleBtn) {
    headerThemeToggleBtn.addEventListener('click', () => {
      const curTheme = localStorage.getItem('tida_theme') || 'light';
      const newTheme = curTheme === 'dark' ? 'light' : 'dark';
      applyTheme(newTheme);
      showToast(`Switched to ${newTheme === 'dark' ? 'Dark' : 'White'} Theme`, 'info');
    });
  }

  // Tools Dropdown Toggle
  function closeToolsMenu() {
    if (toolsDropdownWrapper) {
      toolsDropdownWrapper.classList.remove('open');
    }
  }

  if (toolsMenuBtn && toolsDropdownWrapper) {
    toolsMenuBtn.addEventListener('click', (e) => {
      e.stopPropagation();
      toolsDropdownWrapper.classList.toggle('open');
    });

    document.addEventListener('click', (e) => {
      if (!toolsDropdownWrapper.contains(e.target)) {
        closeToolsMenu();
      }
    });

    toolsDropdownWrapper.querySelectorAll('.dropdown-item').forEach(item => {
      item.addEventListener('click', () => {
        closeToolsMenu();
      });
    });
  }

  // Sales Persons API & Dropdown Population
  async function fetchSalesPersons() {
    try {
      const res = await apiFetch('/api/sales-persons');
      const persons = await res.json();
      state.salesPersons = persons;
      populateSalesPersonDropdowns();
    } catch (e) {
      console.warn("Could not fetch sales persons:", e);
    }
  }

  // Helper to determine currently active user / sales person
  function getActiveSalesPerson() {
    if (state.user && state.user.sales_person_name && state.user.sales_person_name.toLowerCase() !== 'all') {
      return state.user.sales_person_name;
    }
    const remembered = localStorage.getItem('tida_active_sales_person');
    if (remembered && state.salesPersons && state.salesPersons.length) {
      const match = state.salesPersons.find(s => s.name && s.name.toLowerCase() === remembered.toLowerCase());
      if (match) return match.name;
    }
    // Check if logged in user's email matches any sales person name
    if (state.user && state.user.email && state.salesPersons && state.salesPersons.length) {
      const uPrefix = state.user.email.split('@')[0].toLowerCase().replace(/[^a-z0-9]/g, '');
      const match = state.salesPersons.find(s => {
        const sClean = (s.name || '').toLowerCase().replace(/[^a-z0-9]/g, '');
        return sClean.includes(uPrefix) || (uPrefix.length >= 3 && uPrefix.includes(sClean.split(' ')[0]));
      });
      if (match) return match.name;
    }
    // Check dashboard sales person filter if a specific person is selected
    if (filterSalesPerson && filterSalesPerson.value && filterSalesPerson.value.toLowerCase() !== 'unassigned' && filterSalesPerson.value.toLowerCase() !== 'all') {
      return filterSalesPerson.value;
    }
    return '';
  }

  function isValidSalesPersonName(name) {
    if (!name || typeof name !== 'string') return false;
    const s = name.trim();
    if (!s || s.toLowerCase() === 'unassigned' || s.toLowerCase() === 'all') return false;
    if (s.length < 2 || s.length > 35) return false;
    const lower = s.toLowerCase();
    const badWords = ['school', 'class', 'age', 'year', 'height', 'male', 'female', 'student', 'nagar', 'ngr', 'ludhiana', 'child', 'dugri'];
    if (badWords.some(w => lower.includes(w))) return false;
    if (/\d/.test(s)) return false;
    return true;
  }

  function populateSalesPersonDropdowns() {
    const currentFilter = filterSalesPerson ? filterSalesPerson.value : '';
    const currentModalVal = formSalesPerson ? formSalesPerson.value : '';
    const validSalesPersons = (state.salesPersons || []).filter(sp => isValidSalesPersonName(sp.name));

    if (filterSalesPerson) {
      let options = `
        <option value="">All Sales Persons</option>
        <option value="unassigned">Unassigned</option>
      `;
      validSalesPersons.forEach(sp => {
        const name = sp.name;
        options += `<option value="${escapeHtml(name)}">${escapeHtml(name)}</option>`;
      });
      filterSalesPerson.innerHTML = options;

      const isAdmin = (state.user && state.user.role && state.user.role.toLowerCase() === 'admin');
      if (!isAdmin && state.user && state.user.sales_person_name) {
        filterSalesPerson.value = state.user.sales_person_name;
        filterSalesPerson.disabled = true;
        state.salesPerson = state.user.sales_person_name;
      } else {
        filterSalesPerson.disabled = false;
        filterSalesPerson.value = currentFilter;
      }
    }

    if (formSalesPerson) {
      const isValUnassigned = !currentModalVal || currentModalVal === 'Unassigned';
      let formOptions = `<option value="" disabled ${isValUnassigned ? 'selected' : ''}>-- Select Sales Person * --</option>`;
      validSalesPersons.forEach(sp => {
        const name = sp.name;
        formOptions += `<option value="${escapeHtml(name)}">${escapeHtml(name)}</option>`;
      });
      formSalesPerson.innerHTML = formOptions;
      if (currentModalVal && currentModalVal !== 'Unassigned') {
        formSalesPerson.value = currentModalVal;
      } else {
        const activeSp = getActiveSalesPerson();
        if (activeSp && validSalesPersons.some(s => s.name.toLowerCase() === activeSp.toLowerCase())) {
          formSalesPerson.value = activeSp;
        } else {
          formSalesPerson.value = '';
        }
      }
    }

    if (bulkAssignSalesPerson) {
      const currentBulkVal = bulkAssignSalesPerson.value;
      let bulkOptions = `<option value="">-- Select Team Member --</option>`;
      validSalesPersons.forEach(sp => {
        const name = sp.name;
        bulkOptions += `<option value="${escapeHtml(name)}">${escapeHtml(name)}</option>`;
      });
      bulkAssignSalesPerson.innerHTML = bulkOptions;
      bulkAssignSalesPerson.value = currentBulkVal;
    }

    if (newLeadAssigned) {
      const currentNewLeadVal = newLeadAssigned.value || 'Unassigned';
      let newLeadOptions = `<option value="Unassigned">-- Unassigned --</option>`;
      validSalesPersons.forEach(sp => {
        const name = sp.name;
        newLeadOptions += `<option value="${escapeHtml(name)}">${escapeHtml(name)}</option>`;
      });
      newLeadAssigned.innerHTML = newLeadOptions;
      newLeadAssigned.value = currentNewLeadVal;
    }

    updateNotifFilterOptions();
  }

  if (filterSalesPerson) {
    filterSalesPerson.addEventListener('change', () => {
      state.salesPerson = filterSalesPerson.value;
      state.currentPage = 1;
      fetchLeads();
      fetchStats();
    });
  }

  // Bulk Actions Helper & Event Handlers
  function updateBulkAssignBar() {
    if (!bulkAssignBar) return;
    const count = state.selectedLeadIds.size;
    if (count > 0) {
      bulkAssignBar.style.display = 'flex';
      if (bulkSelectedCount) {
        bulkSelectedCount.textContent = `${count} lead${count > 1 ? 's' : ''} selected`;
      }
    } else {
      bulkAssignBar.style.display = 'none';
    }

    // Update master select-all checkbox
    if (selectAllLeads && state.leads.length > 0) {
      const visibleIds = state.leads.map(l => l.id);
      const visibleSelected = visibleIds.filter(id => state.selectedLeadIds.has(id)).length;
      if (visibleSelected === visibleIds.length) {
        selectAllLeads.checked = true;
        selectAllLeads.indeterminate = false;
      } else if (visibleSelected > 0) {
        selectAllLeads.checked = false;
        selectAllLeads.indeterminate = true;
      } else {
        selectAllLeads.checked = false;
        selectAllLeads.indeterminate = false;
      }
    } else if (selectAllLeads) {
      selectAllLeads.checked = false;
      selectAllLeads.indeterminate = false;
    }
  }

  if (selectAllLeads) {
    selectAllLeads.addEventListener('change', () => {
      const isChecked = selectAllLeads.checked;
      state.leads.forEach(l => {
        if (isChecked) {
          state.selectedLeadIds.add(l.id);
        } else {
          state.selectedLeadIds.delete(l.id);
        }
      });
      document.querySelectorAll('.lead-row-checkbox').forEach(chk => {
        chk.checked = isChecked;
        const tr = chk.closest('tr');
        if (tr) {
          if (isChecked) tr.classList.add('row-selected');
          else tr.classList.remove('row-selected');
        }
      });
      updateBulkAssignBar();
    });
  }

  if (bulkCancelBtn) {
    bulkCancelBtn.addEventListener('click', () => {
      state.selectedLeadIds.clear();
      document.querySelectorAll('.lead-row-checkbox').forEach(chk => {
        chk.checked = false;
        const tr = chk.closest('tr');
        if (tr) tr.classList.remove('row-selected');
      });
      updateBulkAssignBar();
    });
  }

  if (bulkAssignBtn) {
    bulkAssignBtn.addEventListener('click', async () => {
      const selectedPerson = bulkAssignSalesPerson ? bulkAssignSalesPerson.value.trim() : '';
      if (!selectedPerson) {
        showToast('Please select a team member from the dropdown', 'warning');
        if (bulkAssignSalesPerson) bulkAssignSalesPerson.focus();
        return;
      }
      if (state.selectedLeadIds.size === 0) {
        showToast('Please select at least one lead using the checkboxes', 'warning');
        return;
      }

      const count = state.selectedLeadIds.size;
      const leadIds = Array.from(state.selectedLeadIds);

      bulkAssignBtn.disabled = true;
      const originalHtml = bulkAssignBtn.innerHTML;
      bulkAssignBtn.innerHTML = `<span>Assigning ${count}...</span>`;

      try {
        const res = await apiFetch('/api/leads/bulk-assign', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            lead_ids: leadIds,
            sales_person: selectedPerson
          })
        });
        const result = await res.json();

        if (res.ok && result.success) {
          showToast(`Successfully assigned ${result.count || count} leads to ${selectedPerson}!`, 'success');
          state.selectedLeadIds.clear();
          if (bulkAssignSalesPerson) bulkAssignSalesPerson.value = '';
          updateBulkAssignBar();
          fetchLeads();
          fetchStats();
        } else {
          showToast(result.error || 'Failed to assign leads.', 'error');
        }
      } catch (err) {
        showToast('Error assigning leads: ' + err.message, 'error');
      } finally {
        bulkAssignBtn.disabled = false;
        bulkAssignBtn.innerHTML = originalHtml;
      }
    });
  }

  // Centers API & Dropdown Population
  async function fetchCenters() {
    try {
      const res = await apiFetch('/api/centers');
      const centers = await res.json();
      state.centers = Array.isArray(centers) ? centers : [];
      populateCenterDropdown();
    } catch (e) {
      console.warn("Could not fetch centers:", e);
    }
  }

  // Cities API & Dropdown Population
  async function fetchCities() {
    try {
      const res = await apiFetch('/api/cities');
      const cities = await res.json();
      if (filterCity && Array.isArray(cities)) {
        const currentVal = state.city || '';
        let options = '<option value="">All Cities</option>';
        cities.forEach(cityName => {
          const selected = (cityName.toLowerCase() === currentVal.toLowerCase()) ? 'selected' : '';
          const label = cityName.toLowerCase() === 'delhi' ? 'Delhi / NCR' : cityName;
          options += `<option value="${escapeHtml(cityName)}" ${selected}>${escapeHtml(label)}</option>`;
        });
        filterCity.innerHTML = options;
      }
    } catch (e) {
      console.warn("Could not fetch cities:", e);
    }
  }

  function populateCenterDropdown() {
    if (filterCenter) {
      const currentVal = state.center || '';
      let options = '<option value="">All Centers</option>';
      state.centers.forEach(centerName => {
        const selected = centerName === currentVal ? 'selected' : '';
        options += `<option value="${escapeHtml(centerName)}" ${selected}>${escapeHtml(centerName)}</option>`;
      });
      filterCenter.innerHTML = options;
    }

    if (newLeadCenter) {
      const curNewLeadCenter = newLeadCenter.value || '';
      let newLeadOptions = '<option value="">-- Select Center (Optional) --</option>';
      state.centers.forEach(centerName => {
        const selected = centerName === curNewLeadCenter ? 'selected' : '';
        newLeadOptions += `<option value="${escapeHtml(centerName)}" ${selected}>${escapeHtml(centerName)}</option>`;
      });
      newLeadCenter.innerHTML = newLeadOptions;
    }
  }

  async function fetchSchools() {
    try {
      const res = await apiFetch('/api/schools');
      const schools = await res.json();
      state.schools = schools || [];
      if (filterSchool) {
        const currentVal = state.school || filterSchool.value || '';
        let options = '<option value="">All Schools</option>';
        state.schools.forEach(sch => {
          const selected = sch === currentVal ? 'selected' : '';
          options += `<option value="${escapeHtml(sch)}" ${selected}>${escapeHtml(sch)}</option>`;
        });
        filterSchool.innerHTML = options;
        if (currentVal && state.schools.includes(currentVal)) {
          filterSchool.value = currentVal;
        }
      }
    } catch (e) {
      console.warn("Could not fetch schools:", e);
    }
  }

  function updateCenterFilterVisibility() {
    const s = state.source;

    // When Fitness Tests Done is selected: show School filter, hide Center filter
    if (s === 'Fitness Tests Done') {
      if (schoolFilterContainer) schoolFilterContainer.style.display = 'flex';
      if (centerFilterContainer) centerFilterContainer.style.display = 'none';
      if (state.center) {
        state.center = '';
        if (filterCenter) filterCenter.value = '';
      }
      fetchSchools();
      return;
    } else {
      if (schoolFilterContainer) schoolFilterContainer.style.display = 'none';
      if (state.school) {
        state.school = '';
        if (filterSchool) filterSchool.value = '';
      }
    }

    if (!centerFilterContainer) return;
    // Show center filter for Academy Leads, Pending Payments, Center Traffic, or All Sources
    // Hide when specifically looking at Home Training
    const showCenter = (s === 'all' || s === 'Academy Leads (Meta Ad)' || s === 'Pending Payment' || s === 'Complete Payment' || s === 'all_pending_category' || s === 'Center Traffic');
    if (showCenter) {
      centerFilterContainer.style.display = 'flex';
    } else {
      centerFilterContainer.style.display = 'none';
      if (state.center) {
        state.center = '';
        if (filterCenter) filterCenter.value = '';
      }
    }
  }

  if (filterSchool) {
    filterSchool.addEventListener('change', () => {
      state.school = filterSchool.value;
      state.currentPage = 1;
      fetchLeads();
      fetchStats();
    });
  }

  if (filterCenter) {
    filterCenter.addEventListener('change', () => {
      state.center = filterCenter.value;
      state.currentPage = 1;
      fetchLeads();
      fetchStats();
    });
  }

  let leadsAbortController = null;

  // Fetch Leads API
  async function fetchLeads() {
    if (leadsAbortController) {
      leadsAbortController.abort();
    }
    leadsAbortController = new AbortController();
    const signal = leadsAbortController.signal;

    leadsTbody.innerHTML = `
      <tr>
        <td colspan="5" class="loading-state">
          <div class="spinner"></div>
          <span>Loading leads data...</span>
        </td>
      </tr>
    `;

    try {
      const params = new URLSearchParams({
        page: state.currentPage,
        limit: state.limit,
        search: state.search,
        stage: state.stage,
        city: state.city,
        program: state.program,
        sales_person: state.salesPerson,
        call_status: state.callStatus
      });
      if (state.source && state.source !== 'all') {
        params.append('source', state.source);
      }
      if (state.school) {
        params.append('school', state.school);
      }
      if (state.hasPaid) {
        params.append('has_paid', '1');
      }
      if (state.paymentStatus && state.paymentStatus !== 'all') {
        params.append('payment_status', state.paymentStatus);
      }
      if (state.center) {
        params.append('center', state.center);
      }
      if (state.datePreset && state.datePreset !== 'all') {
        params.append('date_preset', state.datePreset);
      }
      if (state.startDate) {
        params.append('start_date', state.startDate);
      }
      if (state.endDate) {
        params.append('end_date', state.endDate);
      }
      if (state.organisation && state.organisation !== 'all') {
        params.append('organisation', state.organisation);
      }

      const res = await apiFetch(`/api/leads?${params.toString()}`, { signal });
      const data = await res.json();

      state.leads = data.leads;
      state.totalLeads = data.total;
      state.totalPages = data.total_pages;

      renderLeadsTable();
      renderPagination();
      fetchStats();
      updateDownloadExcelBtn();
    } catch (err) {
      if (err && err.name === 'AbortError') return;
      console.error("Error fetching leads:", err);
      leadsTbody.innerHTML = `
        <tr>
          <td colspan="6" class="loading-state" style="color: #dc2626;">
            Failed to load leads. Check backend connection.
          </td>
        </tr>
      `;
    }
  }

  // Render Leads Table
  function renderLeadsTable() {
    if (state.leads.length === 0) {
      leadsTbody.innerHTML = `
        <tr>
          <td colspan="6" class="loading-state">
            <div style="font-size: 2rem; margin-bottom: 0.5rem;">🎉</div>
            <strong>${state.callStatus === 'new' ? 'Great job! No uncalled leads pending.' : 'No leads match the selected filters.'}</strong>
            <p style="font-size: 0.8rem; color: var(--text-muted); margin-top: 0.25rem;">
              ${state.callStatus === 'new' ? 'Check Completed Numbers or sync fresh leads from Google Sheets.' : 'Try resetting your search or stage filters.'}
            </p>
          </td>
        </tr>
      `;
      tableCountText.textContent = `Showing 0 of ${state.totalLeads} leads`;
      updateBulkAssignBar();
      return;
    }

    const startIdx = (state.currentPage - 1) * state.limit + 1;
    const endIdx = Math.min(startIdx + state.leads.length - 1, state.totalLeads);
    tableCountText.textContent = `Showing ${startIdx}-${endIdx} of ${state.totalLeads} leads`;

    let html = '';
    state.leads.forEach(lead => {
      const progInfo = formatProgram(lead.training_program);
      const slotInfo = formatSlot(lead.time_slot);
      const phoneClean = cleanPhone(lead.phone_number);
      const initials = getInitials(lead.full_name);
      const stageStr = lead.lead_stage || 'New Lead';
      const stageClass = stageStr.replace(/\s+/g, '-');
      const isCallDone = Boolean(lead.call_done);
      const agentName = lead.sales_person && lead.sales_person !== 'Unassigned' ? lead.sales_person : null;

      const agentTagHtml = agentName ? `
        <div class="lead-agent-tag assigned" title="Assigned Agent">
          <svg width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5"><path d="M20 21v-2a4 4 0 0 0-4-4H8a4 4 0 0 0-4 4v2"></path><circle cx="12" cy="7" r="4"></circle></svg>
          <span>${escapeHtml(agentName)}</span>
        </div>
      ` : `
        <div class="lead-agent-tag unassigned" title="Unassigned">
          <svg width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M20 21v-2a4 4 0 0 0-4-4H8a4 4 0 0 0-4 4v2"></path><circle cx="12" cy="7" r="4"></circle></svg>
          <span>Unassigned</span>
        </div>
      `;

      // Dynamic rendering based on Lead Source (Pending Payment, Center Traffic, Home Training)
      let programCellHtml = '';
      let slotCellHtml = '';
      let sourceBadge = '';
      const isPendingPay = (lead.lead_source === 'Pending Payment' || (Number(lead.pending_amount) > 0 && Number(lead.amount_paid) === 0));
      const isCenterTraffic = (lead.lead_source === 'Center Traffic');
      const displayDate = formatDisplayDate(lead.status_date || lead.created_time);
      const isAcademyMeta = (lead.lead_source === 'Academy Leads (Meta Ad)' || (lead.lead_source && lead.lead_source.toLowerCase().includes('academy')));
      const isPaid = (Number(lead.amount_paid) > 0) || (lead.lead_stage === 'Enrolled');

      if (isPendingPay) {
        if (isPaid) {
          sourceBadge = `<span class="source-pill paid" title="Fee Payment Completed">✓ Paid</span>`;
        } else {
          sourceBadge = `<span class="source-pill pending" title="Pending Payment Academy Lead">Pending Pay</span>`;
        }
        const sportName = lead.sport || (lead.training_program ? lead.training_program.split(' - ')[0] : '') || 'Academy Sport';
        const pkgName = lead.package || lead.time_slot || '';

        programCellHtml = `
          <div class="cell-program">
            <span class="program-badge ${isPaid ? 'paid-sport-badge' : 'pending-pay-badge'}">${isPaid ? '🏆' : '💳'} ${escapeHtml(sportName)}</span>
            ${pkgName ? `<div class="lead-sub-tag" title="Package">📦 ${escapeHtml(pkgName)}</div>` : ''}
          </div>
        `;
        const isEnrolledNow = (lead.lead_stage === 'Enrolled') || isPaid;
        const displayAmt = isEnrolledNow ? Number(lead.amount_paid || 0) : Number(lead.pending_amount || lead.amount_paid || 0);
        const amtLabel = isEnrolledNow ? '💰 Paid' : '⏳ Pending';
        const amtStyle = isEnrolledNow ? 'color:#059669;background:#ecfdf5;border:1px solid #a7f3d0;' : '';

        // Show actual amount badge only if amount > 0. Never show "Pending: ₹0"
        const amtHtml = displayAmt > 0
          ? `<span class="badge-pending-amt" style="${amtStyle}" title="${amtLabel} Amount">${amtLabel}: ₹${displayAmt.toLocaleString()}</span>`
          : (pkgName ? `<span class="lead-sub-tag">📦 ${escapeHtml(pkgName)}</span>` : (isPaid ? '<span class="lead-sub-tag enrolled-tag">✓ Enrolled</span>' : '<span class="lead-sub-tag">Pending Pay</span>'));

        slotCellHtml = `
          <div class="cell-slot">
            ${amtHtml}
            ${displayDate ? `<div class="date-tag">📅 ${escapeHtml(displayDate)}</div>` : ''}
          </div>
        `;
      } else if (isAcademyMeta) {
        sourceBadge = `<span class="source-pill academy" title="Academy Meta Ad Lead">🎯 Academy Meta</span>`;
        programCellHtml = `
          <div class="cell-program">
            <span class="program-badge academy-meta-badge">🎯 ${escapeHtml(lead.sport || lead.training_program || 'Academy Sports')}</span>
            ${lead.package ? `<div class="lead-sub-tag" title="Package">📦 ${escapeHtml(lead.package)}</div>` : ''}
          </div>
        `;
        slotCellHtml = `
          <div class="cell-slot">
            <div style="display:flex;align-items:center;gap:0.3rem;"><span class="slot-icon">📱</span><span>${escapeHtml(lead.time_slot || 'Meta Ad')}</span></div>
            ${displayDate ? `<div class="date-tag">📅 ${escapeHtml(displayDate)}</div>` : ''}
          </div>
        `;
      } else if (isCenterTraffic) {
        sourceBadge = `<span class="source-pill center" title="Center visitor lead">Center View</span>`;
        programCellHtml = `
          <div class="cell-program">
            <span class="program-badge center-traffic-badge">🏬 Center Traffic</span>
            <span class="lead-sub-tag">Center Visitor</span>
          </div>
        `;
        slotCellHtml = `
          <div class="cell-slot">
            <div style="display:flex;align-items:center;gap:0.3rem;"><span class="slot-icon">👁️</span><span>Center Visitor</span></div>
            ${displayDate ? `<div class="date-tag">📅 ${escapeHtml(displayDate)}</div>` : ''}
          </div>
        `;
      } else if (lead.lead_source === 'Fitness Tests Done' || (lead.lead_source && lead.lead_source.toLowerCase().includes('fitness')) || lead.school_name) {
        sourceBadge = `<span class="source-pill" style="background:#fef3c7;color:#b45309;border:1px solid #fde68a;" title="Fitness Tests Done">🏋️ Fitness Test</span>`;
        const schoolText = lead.school_name || lead.center || '';
        const classGender = [lead.student_class ? `Class ${lead.student_class}` : '', lead.gender || ''].filter(Boolean).join(' • ');
        programCellHtml = `
          <div class="cell-program">
            <span class="program-badge" style="background:#fef9c3;color:#854d0e;border:1px solid #fde047;">🏋️ ${escapeHtml(lead.training_program || 'Fitness Test')}</span>
            ${schoolText ? `<div class="lead-sub-tag" title="School">🏫 ${escapeHtml(schoolText)}</div>` : ''}
            ${classGender ? `<div class="lead-sub-tag" title="Class & Gender" style="color:#64748b;">🎒 ${escapeHtml(classGender)}</div>` : ''}
          </div>
        `;
        slotCellHtml = `
          <div class="cell-slot">
            ${lead.dob ? `<div style="display:flex;align-items:center;gap:0.3rem;"><span class="slot-icon">🎂</span><span title="Date of Birth">DOB: ${escapeHtml(lead.dob)}</span></div>` : ''}
            ${displayDate ? `<div class="date-tag">📅 ${escapeHtml(displayDate)}</div>` : ''}
          </div>
        `;
      } else if (lead.lead_source === 'Website Leads' || (lead.lead_source && lead.lead_source.toLowerCase().includes('website'))) {
        sourceBadge = `<span class="source-pill" style="background:#e8fad5;color:#081e42;border:1px solid #bae6fd;" title="Website Direct Lead">🌐 Website</span>`;
        programCellHtml = `
          <div class="cell-program">
            <span class="program-badge" style="background:#f0f9ff;color:#0b2c5f;border:1px solid #bae6fd;">🌐 ${escapeHtml(lead.training_program || 'Website Enquiry')}</span>
            ${lead.detailed_remarks ? `<div class="lead-sub-tag" title="Customer Message" style="max-width:220px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">💬 ${escapeHtml(lead.detailed_remarks)}</div>` : ''}
          </div>
        `;
        slotCellHtml = `
          <div class="cell-slot">
            <div style="display:flex;align-items:center;gap:0.3rem;"><span class="slot-icon">🌐</span><span>Web Inquiry</span></div>
            ${displayDate ? `<div class="date-tag">📅 ${escapeHtml(displayDate)}</div>` : ''}
          </div>
        `;
      } else {
        // Standard Home Training
        if (state.source === 'all') {
          sourceBadge = `<span class="source-pill home" title="Home Training">Home Training</span>`;
        }
        programCellHtml = `
          <div class="cell-program">
            <span class="program-badge ${progInfo.badgeClass}">${escapeHtml(progInfo.name)}</span>
            ${lead.package ? `<div class="lead-sub-tag" title="Package">📦 ${escapeHtml(lead.package)}</div>` : ''}
          </div>
        `;
        slotCellHtml = `
          <div class="cell-slot">
            <div style="display:flex;align-items:center;gap:0.3rem;"><span class="slot-icon">${slotInfo.icon}</span><span>${slotInfo.label}</span></div>
            ${displayDate ? `<div class="date-tag">📅 ${escapeHtml(displayDate)}</div>` : ''}
          </div>
        `;
      }

      const locationText = lead.city ? (lead.center && lead.center.toLowerCase() !== lead.city.toLowerCase() ? `${lead.city} (${lead.center})` : lead.city) : (lead.center || 'N/A');
      const isSelected = state.selectedLeadIds.has(lead.id);

      html += `
        <tr data-lead-id="${lead.id}" class="${isSelected ? 'row-selected' : ''}">
          <!-- Checkbox for Bulk Actions -->
          <td class="cell-checkbox">
            <input type="checkbox" class="lead-row-checkbox" data-lead-id="${lead.id}" ${isSelected ? 'checked' : ''} title="Select lead">
          </td>

          <!-- Training Program / Sport -->
          <td>
            ${programCellHtml}
          </td>

          <!-- Preferred Time Slot / Attempted Amount -->
          <td>
            ${slotCellHtml}
          </td>

          <!-- Name & Contact -->
          <td>
            <div class="cell-name-box">
              <div class="name-details">
                <div class="name-badge-row">
                  <span class="lead-name-text">${escapeHtml(lead.full_name || 'Prospect')}</span>
                  ${sourceBadge}
                  ${lead.dup_count && lead.dup_count > 1 ? `<span class="badge-duplicate-count" title="${lead.dup_count} submissions found for this number">🔁 ${lead.dup_count} Inquiries</span>` : ''}
                </div>
                <div class="lead-contact-line">
                  <span class="lead-phone-text clickable-phone-btn" data-phone="${escapeHtml(phoneClean)}" data-name="${escapeHtml(lead.full_name || 'Prospect')}" title="Click to show QR Code to dial from mobile phone">
                    <span class="phone-qr-icon">
                      <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.3">
                        <rect x="3" y="3" width="7" height="7"></rect>
                        <rect x="14" y="3" width="7" height="7"></rect>
                        <rect x="14" y="14" width="7" height="7"></rect>
                        <rect x="3" y="14" width="7" height="7"></rect>
                      </svg>
                    </span>
                    <span>${escapeHtml(phoneClean)}</span>
                  </span>
                  ${phoneClean ? `
                    <span class="inline-quick-links">
                      • <a href="https://wa.me/${formatWaPhone(phoneClean)}" target="_blank" class="wa-chat-link" title="WhatsApp Chat">💬 WhatsApp</a>
                    </span>
                  ` : ''}
                </div>
                ${agentTagHtml}
              </div>
            </div>
          </td>

          <!-- City / Center -->
          <td>
            <div class="cell-city">
              <svg class="city-pin" width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
                <path d="M21 10c0 7-9 13-9 13s-9-6-9-13a9 9 0 0 1 18 0z"></path>
                <circle cx="12" cy="10" r="3"></circle>
              </svg>
              <span title="${escapeHtml(locationText)}">${escapeHtml(locationText)}</span>
            </div>
          </td>

          <!-- Action Button: Add Remarks (for uncalled) vs View Details (for called) -->
          <td class="cell-action">
            ${isCallDone ? `
              <span class="stage-tag ${stageClass}">${escapeHtml(stageStr)}</span>
              <button class="btn btn-action-view btn-sm view-details-btn" data-lead-id="${lead.id}">
                View Details
              </button>
            ` : `
              <button class="btn btn-action-add btn-sm add-remarks-btn" data-lead-id="${lead.id}">
                Add Remarks
              </button>
            `}
          </td>
        </tr>
      `;
    });

    leadsTbody.innerHTML = html;

    // Attach click listeners to clickable phone numbers to open QR Scan to Call
    document.querySelectorAll('.clickable-phone-btn').forEach(btn => {
      btn.addEventListener('click', (e) => {
        e.preventDefault();
        e.stopPropagation();
        const p = btn.getAttribute('data-phone');
        const n = btn.getAttribute('data-name');
        showQrCallModal(p, n);
      });
    });

    // Attach row button click listeners
    document.querySelectorAll('.view-details-btn, .add-remarks-btn').forEach(btn => {
      btn.addEventListener('click', async (e) => {
        e.preventDefault();
        e.stopPropagation();

        if (btn.classList.contains('is-loading') || btn.disabled) return;

        const leadId = btn.getAttribute('data-lead-id');
        const isAddRemarks = btn.classList.contains('add-remarks-btn');

        btn.classList.add('is-loading');
        btn.disabled = true;
        const originalHtml = btn.innerHTML;
        btn.innerHTML = `
          <span class="spinner-sm"></span>
          ${isAddRemarks ? 'Opening...' : 'Loading...'}
        `;

        try {
          await openLeadModal(leadId, isAddRemarks);
        } finally {
          btn.classList.remove('is-loading');
          btn.disabled = false;
          btn.innerHTML = originalHtml;
        }
      });
    });

    // Attach checkbox selection listeners
    document.querySelectorAll('.lead-row-checkbox').forEach(chk => {
      chk.addEventListener('change', (e) => {
        const leadId = chk.getAttribute('data-lead-id');
        const tr = chk.closest('tr');
        if (chk.checked) {
          state.selectedLeadIds.add(leadId);
          if (tr) tr.classList.add('row-selected');
        } else {
          state.selectedLeadIds.delete(leadId);
          if (tr) tr.classList.remove('row-selected');
        }
        updateBulkAssignBar();
      });
    });

    updateBulkAssignBar();
  }

  // Render Pagination
  function renderPagination() {
    paginationInfo.textContent = `Page ${state.currentPage} of ${state.totalPages || 1}`;
    currentPageBadge.textContent = state.currentPage;
    prevPageBtn.disabled = state.currentPage <= 1;
    nextPageBtn.disabled = state.currentPage >= state.totalPages;
  }

  // Fetch Stats & Update Badges
  async function fetchStats() {
    try {
      const params = new URLSearchParams();
      if (state.salesPerson && state.salesPerson !== 'all') {
        params.append('sales_person', state.salesPerson);
      }
      if (state.source && state.source !== 'all') {
        params.append('source', state.source);
      }
      if (state.school) {
        params.append('school', state.school);
      }
      if (state.paymentStatus && state.paymentStatus !== 'all') {
        params.append('payment_status', state.paymentStatus);
      }
      if (state.center) {
        params.append('center', state.center);
      }
      if (state.city) {
        params.append('city', state.city);
      }
      if (state.program) {
        params.append('program', state.program);
      }
      if (state.search) {
        params.append('search', state.search);
      }
      if (state.datePreset && state.datePreset !== 'all') {
        params.append('date_preset', state.datePreset);
      }
      if (state.startDate) {
        params.append('start_date', state.startDate);
      }
      if (state.endDate) {
        params.append('end_date', state.endDate);
      }
      if (state.organisation && state.organisation !== 'all') {
        params.append('organisation', state.organisation);
      }

      const qs = params.toString();
      const url = qs ? `/api/stats?${qs}` : '/api/stats';
      const res = await apiFetch(url);
      const stats = await res.json();

      // Top Segment badges
      if (badgeUncalled) badgeUncalled.textContent = stats.uncontacted ?? 0;
      if (badgeCompleted) badgeCompleted.textContent = stats.calls_done ?? 0;
      if (badgeAll) badgeAll.textContent = stats.total_leads ?? 0;

      // Clean metrics strip
      if (metricUncalled) metricUncalled.textContent = stats.uncontacted ?? 0;
      if (metricFollowup) metricFollowup.textContent = stats.follow_up_count ?? 0;
      if (metricDnp) metricDnp.textContent = stats.dnp_count ?? 0;
      if (metricDemos) metricDemos.textContent = stats.demo_booked_count ?? 0;
      if (metricEnrolled) metricEnrolled.textContent = stats.enrolled_count ?? 0;
      if (metricRevenue) metricRevenue.textContent = `₹${Math.round(stats.total_revenue || 0).toLocaleString()}`;

      updateNotificationBadge(stats.active_notifications);
    } catch (e) {
      console.warn("Could not fetch stats:", e);
    }
  }

  // Notifications API & Filtering (Defaults to Today!)
  async function fetchNotifications(dateFilter = null) {
    if (dateFilter) {
      state.notifDateFilter = dateFilter;
    }
    const curDateFilter = state.notifDateFilter || 'today';
    try {
      const res = await apiFetch(`/api/notifications?date=${encodeURIComponent(curDateFilter)}`);
      const list = await res.json();
      state.notifications = (list || []).filter(n => {
        if (n.is_dismissed) return false;
        if (acknowledgedReminders.has(n.id) || acknowledgedReminders.has(String(n.id))) return false;
        const k = `${n.phone_number}_${n.scheduled_time}`;
        if (acknowledgedReminders.has(k)) return false;
        return true;
      });

      updateNotifFilterOptions();
      renderNotificationList();

      if (curDateFilter === 'today') {
        const activeCount = state.notifications.filter(n => !n.is_completed).length;
        updateNotificationBadge(activeCount);
        if (activeCount === 0 && reminderToast) {
          reminderToast.style.display = 'none';
        }
      }
    } catch (e) {
      console.warn("Failed to fetch notifications:", e);
    }
  }

  function updateNotificationBadge(count) {
    if (count > 0) {
      notifBadge.textContent = count;
      notifBadge.style.display = 'flex';
    } else {
      notifBadge.style.display = 'none';
    }
  }

  function updateNotifFilterOptions() {
    // 1. Populate Sales Person filter in Drawer
    if (notifFilterSales) {
      const currentSelectedSales = notifFilterSales.value || '';
      const salesSet = new Set();
      (state.salesPersons || []).forEach(sp => {
        if (sp.name && sp.name.trim() && sp.name.toLowerCase() !== 'unassigned') {
          salesSet.add(sp.name.trim());
        }
      });
      (state.notifications || []).forEach(n => {
        if (n.sales_person && n.sales_person.trim() && n.sales_person.toLowerCase() !== 'unassigned' && n.sales_person !== '-') {
          salesSet.add(n.sales_person.trim());
        }
      });

      let salesHtml = `
        <option value="">All Sales Persons</option>
        <option value="unassigned">Unassigned</option>
      `;
      Array.from(salesSet).sort().forEach(name => {
        salesHtml += `<option value="${escapeHtml(name)}">${escapeHtml(name)}</option>`;
      });
      notifFilterSales.innerHTML = salesHtml;
      notifFilterSales.value = currentSelectedSales;
    }

    // 2. Populate Status filter in Drawer
    if (notifFilterStatus) {
      const currentSelectedStatus = notifFilterStatus.value || '';
      const defaultStatuses = ['Follow Up', 'Callback required', 'DNP', 'Visit Schedule'];
      const statusSet = new Set(defaultStatuses);
      (state.notifications || []).forEach(n => {
        if (n.reminder_type && n.reminder_type.trim()) {
          statusSet.add(n.reminder_type.trim());
        }
        if (n.lead_stage && n.lead_stage.trim()) {
          statusSet.add(n.lead_stage.trim());
        }
      });

      let statusHtml = `<option value="">All Statuses</option>`;
      Array.from(statusSet).forEach(st => {
        statusHtml += `<option value="${escapeHtml(st)}">${escapeHtml(st)}</option>`;
      });
      notifFilterStatus.innerHTML = statusHtml;
      notifFilterStatus.value = currentSelectedStatus;
    }
  }

  function renderNotificationList() {
    const rawList = state.notifications || [];
    const totalCount = rawList.length;

    const searchQuery = (notifSearchInput ? notifSearchInput.value : '').trim().toLowerCase();
    const cleanSearchDigits = searchQuery.replace(/\D/g, '');
    if (notifSearchClear) {
      notifSearchClear.style.display = searchQuery ? 'inline-block' : 'none';
    }

    const selectedSales = (notifFilterSales ? notifFilterSales.value : '').trim().toLowerCase();
    const selectedStatus = (notifFilterStatus ? notifFilterStatus.value : '').trim().toLowerCase();

    const hasActiveFilters = Boolean(searchQuery || selectedSales || selectedStatus);
    if (notifResetFiltersBtn) {
      notifResetFiltersBtn.style.display = hasActiveFilters ? 'inline-block' : 'none';
    }

    const filtered = rawList.filter(n => {
      // 1. Search Query: Customer Name or Phone Number
      if (searchQuery) {
        const name = (n.lead_name || '').toLowerCase();
        const phone = (n.phone_number || '').toLowerCase();
        const rawDigits = phone.replace(/\D/g, '');
        const msg = (n.message || '').toLowerCase();

        const matchesName = name.includes(searchQuery);
        const matchesPhone = phone.includes(searchQuery);
        const matchesDigits = cleanSearchDigits.length >= 2 && rawDigits.includes(cleanSearchDigits);
        const matchesMsg = msg.includes(searchQuery);

        if (!matchesName && !matchesPhone && !matchesDigits && !matchesMsg) {
          return false;
        }
      }

      // 2. Sales Person Filter
      if (selectedSales) {
        const sp = (n.sales_person || '').trim().toLowerCase();
        if (selectedSales === 'unassigned') {
          if (sp && sp !== 'unassigned' && sp !== '-' && sp !== 'none') {
            return false;
          }
        } else {
          if (sp !== selectedSales) {
            return false;
          }
        }
      }

      // 3. Status Filter (e.g., DNP, Follow Up, Visit Schedule)
      if (selectedStatus) {
        const remType = (n.reminder_type || '').trim().toLowerCase();
        const stage = (n.lead_stage || '').trim().toLowerCase();
        const norm = str => str.replace(/[-\s_]+/g, ' ').trim();
        const target = norm(selectedStatus);
        const matchRem = norm(remType).includes(target) || target.includes(norm(remType));
        const matchStage = norm(stage).includes(target) || target.includes(norm(stage));

        if (!matchRem && !matchStage) {
          return false;
        }
      }

      return true;
    });

    if (notifFilterCount) {
      const dateLabels = {
        today: 'Today',
        overdue: 'Overdue',
        upcoming: 'Upcoming',
        all: 'All Dates'
      };
      const curLabel = dateLabels[state.notifDateFilter || 'today'] || 'Today';
      if (totalCount === 0) {
        notifFilterCount.textContent = `No reminders for ${curLabel}`;
      } else if (hasActiveFilters) {
        notifFilterCount.textContent = `Showing ${filtered.length} of ${totalCount} reminders (${curLabel})`;
      } else {
        notifFilterCount.textContent = `Showing ${totalCount} reminders for ${curLabel}`;
      }
    }

    if (filtered.length === 0) {
      if (totalCount === 0) {
        notifList.innerHTML = `<div class="empty-notif">No pending call reminders.</div>`;
      } else {
        notifList.innerHTML = `
          <div class="empty-notif">
            <div style="font-size: 1.5rem; margin-bottom: 0.4rem;">🔍</div>
            <strong>No matching reminders found</strong>
            <p style="margin-top: 0.35rem; font-size: 0.8rem; color: #94a3b8;">Try clearing or adjusting your search keyword or filters.</p>
          </div>
        `;
      }
      return;
    }

    let html = '';
    filtered.forEach(n => {
      const isCompleted = Boolean(n.is_completed);
      const typeClass = (n.reminder_type || 'Follow-Up').replace(/\s+/g, '-');
      const cleanPhoneNum = cleanPhone(n.phone_number);
      const spName = n.sales_person && n.sales_person.trim() && n.sales_person.toLowerCase() !== 'unassigned' ? n.sales_person.trim() : null;

      html += `
        <div class="notif-item ${typeClass}" style="${isCompleted ? 'opacity: 0.6; background: #f8fafc;' : ''}">
          <div class="notif-item-header">
            <div class="notif-header-left">
              <span class="notif-type-tag">${escapeHtml(n.reminder_type || 'Reminder')}</span>
              ${spName ? `
                <span class="notif-sales-tag" title="Assigned Sales Person">👤 ${escapeHtml(spName)}</span>
              ` : `
                <span class="notif-sales-tag unassigned" title="Sales Person Unassigned">👤 Unassigned</span>
              `}
            </div>
            <span class="notif-time-badge">${formatDateTimeDisplay(n.scheduled_time)}</span>
          </div>
          <div class="notif-message">${escapeHtml(n.message)}</div>
          <div class="notif-actions">
            ${cleanPhoneNum ? `
              <button type="button" class="notif-action-btn notif-qr-btn" data-phone="${cleanPhoneNum}" data-name="${escapeHtml(n.lead_name || 'Prospect')}" title="Scan QR Code to Call from Mobile">📱 QR</button>
              <a href="tel:${stripCountryCode(cleanPhoneNum) || cleanPhoneNum}" class="notif-action-btn call-now" title="Call ${stripCountryCode(cleanPhoneNum) || cleanPhoneNum}">📞 Call</a>
              <a href="https://wa.me/${formatWaPhone(cleanPhoneNum)}" target="_blank" class="notif-action-btn wa-btn" title="WhatsApp Message">💬 WA</a>
            ` : ''}
            <button class="notif-action-btn open-lead-from-notif" data-lead-id="${n.lead_id}">Open Lead</button>
            ${!isCompleted ? `
              <button class="notif-action-btn done-btn complete-notif-btn" data-notif-id="${n.id}">✓ Done</button>
            ` : `
              <span style="font-size: 0.725rem; color: #10b981; font-weight: 600; padding: 0.25rem 0.5rem;">✓ Completed</span>
            `}
          </div>
        </div>
      `;
    });

    notifList.innerHTML = html;

    document.querySelectorAll('.notif-qr-btn').forEach(btn => {
      btn.addEventListener('click', (e) => {
        e.preventDefault();
        e.stopPropagation();
        showQrCallModal(btn.getAttribute('data-phone'), btn.getAttribute('data-name'));
      });
    });

    document.querySelectorAll('.open-lead-from-notif').forEach(btn => {
      btn.addEventListener('click', async (e) => {
        e.preventDefault();
        e.stopPropagation();
        if (btn.classList.contains('is-loading') || btn.disabled) return;
        btn.classList.add('is-loading');
        btn.disabled = true;
        const leadId = btn.getAttribute('data-lead-id');
        closeNotificationDrawer();
        try {
          await openLeadModal(leadId);
        } finally {
          btn.classList.remove('is-loading');
          btn.disabled = false;
        }
      });
    });

    document.querySelectorAll('.complete-notif-btn').forEach(btn => {
      btn.addEventListener('click', async () => {
        const notifId = btn.getAttribute('data-notif-id');
        await apiFetch(`/api/notifications/${notifId}/action`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ action: 'complete' })
        });
        showToast('Reminder marked as completed', 'success');
        fetchNotifications();
      });
    });
  }

  function formatDateTimeDisplay(dateStr) {
    if (!dateStr) return 'Scheduled';
    try {
      const rawDate = dateStr.replace('T', ' ').slice(0, 10);
      const todayIso = new Date().toISOString().slice(0, 10);

      const d = new Date(dateStr);
      if (isNaN(d.getTime())) return dateStr;

      const timeStr = d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });

      if (rawDate === todayIso) {
        return `📅 Today, ${timeStr}`;
      }

      const targetDate = new Date(rawDate);
      const todayDate = new Date(todayIso);
      const diffDays = Math.round((targetDate - todayDate) / 86400000);

      if (diffDays === -1) {
        return `⚠️ Yesterday, ${timeStr}`;
      } else if (diffDays === 1) {
        return `Tomorrow, ${timeStr}`;
      } else if (diffDays < -1) {
        return `⚠️ ${d.toLocaleDateString([], { month: 'short', day: 'numeric' })}, ${timeStr}`;
      } else {
        return `🔮 ${d.toLocaleDateString([], { month: 'short', day: 'numeric' })}, ${timeStr}`;
      }
    } catch {
      return dateStr;
    }
  }

  // Safe Lead Details Modal Workflow
  let leadModalOpenedAt = 0;
  let leadModalMousedownOnBackdrop = false;

  async function openLeadModal(leadId, isAddRemarksMode = false) {
    try {
      const res = await apiFetch(`/api/leads/${leadId}`);
      if (!res.ok) throw new Error("Lead not found");
      const lead = await res.json();
      state.selectedLead = lead;

      if (modalLeadId) modalLeadId.value = lead.id;
      if (modalLeadName) modalLeadName.textContent = lead.full_name || 'Prospect';
      if (modalLeadCity) modalLeadCity.textContent = lead.city || 'N/A';
      if (modalLeadEmail) modalLeadEmail.textContent = lead.email || 'Not provided';
      if (modalLeadProgram) modalLeadProgram.textContent = formatProgram(lead.training_program).name;
      if (modalLeadSlot) modalLeadSlot.textContent = formatSlot(lead.time_slot).label;

      const currentSalesPerson = lead.sales_person || 'Unassigned';
      if (modalLeadSalesPerson) modalLeadSalesPerson.textContent = currentSalesPerson;

      // Lead Source, Center, Package details
      if (modalLeadSource) modalLeadSource.textContent = lead.lead_source || 'Home Training';
      if (modalLeadCenter) modalLeadCenter.textContent = lead.center || '-';
      if (infoItemCenter) infoItemCenter.style.display = lead.center ? 'flex' : 'none';

      // School & Student info for Fitness Tests Done
      const infoItemSchool = document.getElementById('info-item-school');
      const modalLeadSchool = document.getElementById('modal-lead-school');
      const infoItemDob = document.getElementById('info-item-dob');
      const modalLeadDob = document.getElementById('modal-lead-dob');
      const infoItemClass = document.getElementById('info-item-class');
      const modalLeadClass = document.getElementById('modal-lead-class');
      const infoItemGender = document.getElementById('info-item-gender');
      const modalLeadGender = document.getElementById('modal-lead-gender');

      const schoolVal = lead.school_name || (lead.lead_source === 'Fitness Tests Done' ? lead.center : '');
      if (infoItemSchool && modalLeadSchool) {
        if (schoolVal) {
          modalLeadSchool.textContent = schoolVal;
          infoItemSchool.style.display = 'flex';
        } else {
          infoItemSchool.style.display = 'none';
        }
      }
      if (infoItemDob && modalLeadDob) {
        if (lead.dob) {
          modalLeadDob.textContent = lead.dob;
          infoItemDob.style.display = 'flex';
        } else {
          infoItemDob.style.display = 'none';
        }
      }
      if (infoItemClass && modalLeadClass) {
        if (lead.student_class) {
          modalLeadClass.textContent = lead.student_class;
          infoItemClass.style.display = 'flex';
        } else {
          infoItemClass.style.display = 'none';
        }
      }
      if (infoItemGender && modalLeadGender) {
        if (lead.gender) {
          modalLeadGender.textContent = lead.gender;
          infoItemGender.style.display = 'flex';
        } else {
          infoItemGender.style.display = 'none';
        }
      }

      if (infoItemPackage && modalLeadPackage) {
        const parts = [];
        if (lead.sport) parts.push(lead.sport);
        if (lead.package) parts.push(lead.package);
        if (lead.amount_paid > 0 && lead.lead_source === 'Pending Payment') parts.push(`₹${Number(lead.amount_paid).toLocaleString()} Attempted`);
        if (parts.length > 0) {
          modalLeadPackage.textContent = parts.join(' • ');
          infoItemPackage.style.display = 'flex';
        } else {
          infoItemPackage.style.display = 'none';
        }
      }

      const currentStage = lead.lead_stage || 'New Lead';
      if (modalLeadCurrentStage) {
        modalLeadCurrentStage.textContent = currentStage;
        modalLeadCurrentStage.className = `stage-pill stage-tag ${currentStage.replace(/\s+/g, '-')}`;
      }

      // Phone & Quick Links (QR Scan to Call & WhatsApp)
      const cleanPhoneNum = cleanPhone(lead.phone_number);
      if (modalLeadPhone) {
        modalLeadPhone.textContent = cleanPhoneNum || 'N/A';
        modalLeadPhone.style.cursor = 'pointer';
        modalLeadPhone.onclick = () => showQrCallModal(cleanPhoneNum, lead.full_name);
      }
      const modalQrCallBtn = document.getElementById('modal-qr-call-btn');
      if (modalQrCallBtn) {
        modalQrCallBtn.onclick = (e) => {
          e.preventDefault();
          showQrCallModal(cleanPhoneNum, lead.full_name);
        };
      }
      if (modalCallBtn) modalCallBtn.href = cleanPhoneNum ? `tel:${stripCountryCode(cleanPhoneNum) || cleanPhoneNum}` : '#';
      if (modalWaBtn) modalWaBtn.href = cleanPhoneNum ? `https://wa.me/${formatWaPhone(cleanPhoneNum)}` : '#';

      // Existing remarks
      if (modalExistingRemarks) modalExistingRemarks.textContent = lead.detailed_remarks || 'No prior remarks recorded.';

      // Duplicate Inquiries / Multiple Submissions History
      const dupContainer = document.getElementById('modal-dup-inquiries-container');
      const dupCountEl = document.getElementById('modal-dup-count');
      const dupListEl = document.getElementById('modal-dup-entries-list');

      if (dupContainer && dupListEl) {
        const dupEntries = lead.duplicate_entries || [];
        const dupCount = lead.duplicate_count || dupEntries.length || 0;

        if (dupCount > 1) {
          dupContainer.style.display = 'block';
          if (dupCountEl) dupCountEl.textContent = dupCount;

          let dupHtml = '';
          dupEntries.forEach((entry) => {
            const isCurrent = (entry.id === lead.id);
            const entryDate = formatDisplayDate(entry.created_time) || 'Recent';
            const entryProg = entry.training_program || entry.sport || 'Sports / Fitness';
            const entrySrc = entry.lead_source || 'Home Training';
            const entryStage = entry.lead_stage || 'New Lead';

            dupHtml += `
              <div class="dup-entry-item" style="${isCurrent ? 'border-left: 3.5px solid #0b2c5f; background: #f4fceb;' : ''}">
                <div class="dup-entry-top">
                  <span class="dup-date">📅 ${escapeHtml(entryDate)} ${isCurrent ? '<span style="color:#0b2c5f; font-size:0.7rem; font-weight:700;">(Current Record)</span>' : ''}</span>
                  <span class="dup-source-tag">${escapeHtml(entrySrc)}</span>
                  <span class="dup-stage-tag">${escapeHtml(entryStage)}</span>
                </div>
                <div class="dup-entry-details">
                  <div><strong>Program:</strong> ${escapeHtml(entryProg)}</div>
                  ${entry.center ? `<div><strong>Center:</strong> ${escapeHtml(entry.center)}</div>` : (entry.city ? `<div><strong>City:</strong> ${escapeHtml(entry.city)}</div>` : '')}
                  ${entry.time_slot ? `<div><strong>Slot:</strong> ${escapeHtml(entry.time_slot)}</div>` : ''}
                  ${entry.package ? `<div><strong>Package:</strong> ${escapeHtml(entry.package)}</div>` : ''}
                  ${entry.sales_person && entry.sales_person !== 'Unassigned' ? `<div><strong>Agent:</strong> ${escapeHtml(entry.sales_person)}</div>` : ''}
                </div>
                ${entry.detailed_remarks ? `<div class="dup-entry-remarks"><strong>Remarks:</strong> ${escapeHtml(entry.detailed_remarks)}</div>` : ''}
              </div>
            `;
          });
          dupListEl.innerHTML = dupHtml;
        } else {
          dupContainer.style.display = 'none';
          dupListEl.innerHTML = '';
        }
      }

      // Reset form
      if (leadUpdateForm) leadUpdateForm.reset();
      if (callerNotesInput) {
        callerNotesInput.value = '';
        callerNotesInput.classList.remove('input-error');
      }

      // Assign to Sales Person: prefill with existing assignee or active sales person
      if (formSalesPerson) {
        const isAdmin = (state.user && state.user.role && state.user.role.toLowerCase() === 'admin');
        if (!isAdmin && state.user && state.user.sales_person_name) {
          formSalesPerson.value = state.user.sales_person_name;
          formSalesPerson.disabled = true;
        } else {
          formSalesPerson.disabled = false;
          if (currentSalesPerson && currentSalesPerson !== 'Unassigned') {
            formSalesPerson.value = currentSalesPerson;
          } else {
            const activeSp = getActiveSalesPerson();
            formSalesPerson.value = activeSp || '';
          }
        }
        formSalesPerson.classList.remove('input-error');
      }

      if (formLeadStage) {
        formLeadStage.classList.remove('input-error');
        const hasOpt = Array.from(formLeadStage.options).some(o => o.value === lead.lead_stage);
        if (hasOpt && lead.lead_stage) {
          formLeadStage.value = lead.lead_stage;
        } else {
          formLeadStage.value = isAddRemarksMode ? 'Follow Up' : '';
        }
      }

      if (formLeadStage) updateDynamicSections(formLeadStage.value);

      if (amountPaidInput) {
        amountPaidInput.setAttribute('step', 'any');
        amountPaidInput.value = (lead.amount_paid > 0) ? lead.amount_paid : (lead.pending_amount > 0 ? lead.pending_amount : '');
      }

      if (enrolledPackageInput) {
        enrolledPackageInput.value = lead.package || '';
      }

      // Status Date summary display & auto-captured date input
      const currentStatusDate = lead.status_date || lead.payment_date || (lead.last_updated_at ? lead.last_updated_at.slice(0, 10) : '') || lead.created_time;
      if (modalLeadStatusDate) {
        modalLeadStatusDate.textContent = formatDisplayDate(currentStatusDate) || 'Today';
      }

      const todayIST = getTodayIST();
      if (formStatusDate) {
        formStatusDate.value = todayIST;
      }
      if (autoCapturedDateText) {
        autoCapturedDateText.textContent = formatDisplayDate(todayIST);
      }
      if (dateCapturedIndicator) {
        dateCapturedIndicator.style.display = 'none';
      }

      if (leadModal) {
        leadModal.style.display = 'flex';
        leadModalOpenedAt = Date.now();
      }

      if (isAddRemarksMode && callerNotesInput) {
        setTimeout(() => {
          if (leadModal && leadModal.style.display === 'flex') {
            callerNotesInput.focus();
          }
        }, 150);
      }
    } catch (err) {
      console.error("Error opening lead modal:", err);
      showToast('Failed to load lead details: ' + (err.message || err), 'error');
    }
  }

  function closeLeadModal() {
    if (leadModal) leadModal.style.display = 'none';
    state.selectedLead = null;
    leadModalMousedownOnBackdrop = false;
  }

  // Dynamic Conditional Sections Toggle
  function updateDynamicSections(selectedStage) {
    sectionDnp.style.display = (selectedStage === 'DNP' || selectedStage === 'Callback required') ? 'flex' : 'none';
    sectionFollowUp.style.display = (selectedStage === 'Follow Up') ? 'flex' : 'none';
    sectionDemoBooked.style.display = (selectedStage === 'Visit Schedule') ? 'flex' : 'none';
    sectionEnrolled.style.display = (selectedStage === 'Enrolled') ? 'flex' : 'none';

    const now = new Date();
    if ((selectedStage === 'DNP' || selectedStage === 'Callback required') && !dnpTimeInput.value) {
      const in30 = new Date(now.getTime() + 30 * 60000);
      dnpTimeInput.value = toLocalISOString(in30);
    } else if (selectedStage === 'Follow Up' && !followupDatetimeInput.value) {
      const tomorrow11 = new Date(now);
      tomorrow11.setDate(tomorrow11.getDate() + 1);
      tomorrow11.setHours(11, 0, 0, 0);
      followupDatetimeInput.value = toLocalISOString(tomorrow11);
    } else if (selectedStage === 'Visit Schedule' && !demoDatetimeInput.value) {
      const tomorrow10 = new Date(now);
      tomorrow10.setDate(tomorrow10.getDate() + 1);
      tomorrow10.setHours(10, 0, 0, 0);
      demoDatetimeInput.value = toLocalISOString(tomorrow10);
    }
  }

  function toLocalISOString(date) {
    const pad = n => String(n).padStart(2, '0');
    return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}T${pad(date.getHours())}:${pad(date.getMinutes())}`;
  }

  formLeadStage.addEventListener('change', (e) => {
    updateDynamicSections(e.target.value);
    const todayIST = getTodayIST();
    if (formStatusDate) {
      formStatusDate.value = todayIST;
    }
    if (autoCapturedDateText) {
      autoCapturedDateText.textContent = formatDisplayDate(todayIST);
    }
    if (dateCapturedIndicator) {
      dateCapturedIndicator.style.display = 'inline';
      dateCapturedIndicator.textContent = `✓ Auto-Captured: ${formatDisplayDate(todayIST)}`;
      setTimeout(() => {
        if (dateCapturedIndicator) dateCapturedIndicator.style.display = 'none';
      }, 3500);
    }
  });

  // Preset shortcuts
  document.querySelectorAll('.preset-btn').forEach(btn => {
    btn.addEventListener('click', () => {
      const minutes = parseInt(btn.getAttribute('data-minutes'));
      const preset = btn.getAttribute('data-preset');
      const now = new Date();

      if (minutes) {
        const target = new Date(now.getTime() + minutes * 60000);
        dnpTimeInput.value = toLocalISOString(target);
      } else if (preset) {
        const target = new Date(now);
        if (preset === 'tomorrow_10am') {
          target.setDate(target.getDate() + 1);
          target.setHours(10, 0, 0, 0);
          dnpTimeInput.value = toLocalISOString(target);
        } else if (preset === 'today_evening') {
          target.setHours(17, 0, 0, 0);
          followupDatetimeInput.value = toLocalISOString(target);
        } else if (preset === 'tomorrow_11am') {
          target.setDate(target.getDate() + 1);
          target.setHours(11, 0, 0, 0);
          followupDatetimeInput.value = toLocalISOString(target);
        } else if (preset === 'tomorrow_4pm') {
          target.setDate(target.getDate() + 1);
          target.setHours(16, 0, 0, 0);
          followupDatetimeInput.value = toLocalISOString(target);
        } else if (preset === 'in_2_days') {
          target.setDate(target.getDate() + 2);
          target.setHours(11, 0, 0, 0);
          followupDatetimeInput.value = toLocalISOString(target);
        }
      }
    });
  });

  // Floating 10-Minute Reminder Popup Elements
  const reminderToast = document.getElementById('reminder-toast');
  const popupCountdown = document.getElementById('popup-countdown');
  const popupLeadName = document.getElementById('popup-lead-name');
  const popupLeadPhone = document.getElementById('popup-lead-phone');
  const popupLeadMsg = document.getElementById('popup-lead-msg');
  const popupCallBtn = document.getElementById('popup-call-btn');
  const popupWaLink = document.getElementById('popup-wa-link');
  const popupSnoozeBtn = document.getElementById('popup-snooze-btn');
  const popupAckBtn = document.getElementById('popup-ack-btn');
  const popupMuteBtn = document.getElementById('popup-mute-btn');
  const soundStatusIcon = document.getElementById('sound-status-icon');
  const soundStatusBadge = document.getElementById('sound-status-badge');

  let activePopupReminderId = null;
  const snoozedReminders = {}; // notifId -> timestamp
  const acknowledgedReminders = new Set();

  // Load persistent acknowledged reminders from localStorage
  try {
    const savedAck = JSON.parse(localStorage.getItem('tida_ack_notifs') || '[]');
    if (Array.isArray(savedAck)) {
      savedAck.forEach(k => {
        if (k) {
          acknowledgedReminders.add(k);
          acknowledgedReminders.add(String(k));
        }
      });
    }
  } catch (e) {
    console.warn("Could not load acknowledged reminders from localStorage:", e);
  }

  function updateMuteUI() {
    const isMuted = Boolean(state.notificationsMuted);
    if (soundToggle) soundToggle.checked = !isMuted;
    if (soundStatusIcon) soundStatusIcon.textContent = isMuted ? '🔕' : '🔔';
    if (soundStatusBadge) {
      soundStatusBadge.textContent = isMuted ? 'Muted' : 'Active';
      soundStatusBadge.className = `notif-status-badge ${isMuted ? 'muted' : ''}`;
    }
    if (notifToggleBtn) {
      notifToggleBtn.title = isMuted ? 'Reminders & Notifications (Muted)' : 'Reminders & Follow-up Notifications';
    }
  }

  function setNotificationsMuted(isMuted, showFeedback = true) {
    state.notificationsMuted = Boolean(isMuted);
    state.soundEnabled = !isMuted;
    try {
      localStorage.setItem('tida_notifications_muted', isMuted ? 'true' : 'false');
    } catch (e) {}

    updateMuteUI();

    if (isMuted) {
      if (reminderToast) reminderToast.style.display = 'none';
      if (showFeedback) showToast('Notifications & popups are now MUTED', 'info');
    } else {
      if (showFeedback) showToast('Notifications & popups are ENABLED', 'info');
      checkTenMinuteReminders();
    }
  }

  // Initial Mute UI synchronization
  updateMuteUI();

  if (popupMuteBtn) {
    popupMuteBtn.addEventListener('click', (e) => {
      e.stopPropagation();
      setNotificationsMuted(true, true);
    });
  }

  function markReminderAcknowledged(id) {
    if (!id) return;
    acknowledgedReminders.add(id);
    acknowledgedReminders.add(String(id));

    const notifObj = (state.notifications || []).find(n => n.id === id || String(n.id) === String(id));
    if (notifObj) {
      notifObj.is_dismissed = 1;
      const notifKey = `${notifObj.phone_number}_${notifObj.scheduled_time}`;
      acknowledgedReminders.add(notifKey);
    }

    try {
      localStorage.setItem('tida_ack_notifs', JSON.stringify(Array.from(acknowledgedReminders)));
    } catch (e) {
      console.warn("Could not save acknowledged reminders:", e);
    }

    // Call server API to persist dismissal in database and Google Sheet
    apiFetch(`/api/notifications/${id}/action`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ action: 'dismiss' })
    }).catch(err => console.warn('Could not dismiss notification on server:', err));

    // Remove from state.notifications and update UI badge
    state.notifications = (state.notifications || []).filter(n => n.id !== id && String(n.id) !== String(id));
    renderNotificationList();
    const activeCount = state.notifications.filter(n => !n.is_completed && !n.is_dismissed).length;
    updateNotificationBadge(activeCount);
  }

  function checkTenMinuteReminders() {
    // If notifications are muted, do NOT display any reminder popup!
    if (state.notificationsMuted || !state.soundEnabled) {
      if (reminderToast) reminderToast.style.display = 'none';
      return;
    }

    if (!state.notifications || state.notifications.length === 0) {
      if (reminderToast) reminderToast.style.display = 'none';
      return;
    }
    const now = Date.now();
    let hasActiveReminder = false;

    for (const n of state.notifications) {
      if (n.is_completed || n.is_dismissed) continue;
      if (acknowledgedReminders.has(n.id) || acknowledgedReminders.has(String(n.id))) continue;
      const notifKey = `${n.phone_number}_${n.scheduled_time}`;
      if (acknowledgedReminders.has(notifKey)) continue;
      if (snoozedReminders[n.id] && now < snoozedReminders[n.id]) continue;

      if (n.scheduled_time) {
        const scheduledMs = new Date(n.scheduled_time).getTime();
        if (!isNaN(scheduledMs)) {
          const diffMs = scheduledMs - now;
          // 10 minutes before (<= 10 mins) or overdue by up to 3 hours
          if (diffMs <= 10 * 60 * 1000 && diffMs >= -3 * 3600 * 1000) {
            hasActiveReminder = true;
            activePopupReminderId = n.id;
            popupLeadName.textContent = n.lead_name || 'Prospect';
            const p = cleanPhone(n.phone_number);
            if (popupLeadPhone) {
              popupLeadPhone.textContent = p || '';
              popupLeadPhone.style.cursor = 'pointer';
              popupLeadPhone.title = 'Click to show QR Code to dial from mobile';
              popupLeadPhone.onclick = () => showQrCallModal(p, n.lead_name);
            }
            if (popupCallBtn) popupCallBtn.href = p ? `tel:${stripCountryCode(p) || p}` : '#';
            if (popupWaLink) {
              if (p) {
                popupWaLink.href = `https://wa.me/${formatWaPhone(p)}`;
                popupWaLink.style.display = 'inline-flex';
              } else {
                popupWaLink.style.display = 'none';
              }
            }
            popupLeadMsg.textContent = n.message || `Scheduled call due`;

            if (popupCountdown) {
              popupCountdown.style.display = 'inline-block';
              if (diffMs > 60000) {
                const mins = Math.ceil(diffMs / 60000);
                popupCountdown.textContent = `In ${mins} mins`;
              } else if (diffMs > 0) {
                popupCountdown.textContent = `In 1 min`;
              } else {
                popupCountdown.textContent = `Due Now!`;
              }
            }

            reminderToast.style.display = 'flex';
            playNotificationChime();
            break;
          }
        }
      }
    }

    if (!hasActiveReminder && reminderToast) {
      reminderToast.style.display = 'none';
    }
  }

  if (popupAckBtn) {
    popupAckBtn.addEventListener('click', () => {
      if (activePopupReminderId) {
        markReminderAcknowledged(activePopupReminderId);
      }
      activePopupReminderId = null;
      if (reminderToast) reminderToast.style.display = 'none';
    });
  }

  if (popupSnoozeBtn) {
    popupSnoozeBtn.addEventListener('click', () => {
      if (activePopupReminderId) {
        // Remind me after 5 minutes (5 * 60 * 1000 ms)
        snoozedReminders[activePopupReminderId] = Date.now() + 5 * 60 * 1000;
        showToast('Reminder snoozed. We will alert you again in 5 minutes.', 'info');
      }
      if (reminderToast) reminderToast.style.display = 'none';
    });
  }

  // Save Lead Form Submission (INSTANT FEEDBACK + LOADER)
  leadUpdateForm.addEventListener('submit', async (e) => {
    e.preventDefault();
    const leadId = modalLeadId.value;
    const stage = formLeadStage.value;
    const notes = callerNotesInput.value.trim();
    const salesPersonVal = formSalesPerson ? formSalesPerson.value.trim() : '';

    // 1. Mandatory Lead Assignment
    if (!salesPersonVal || salesPersonVal.toLowerCase() === 'unassigned') {
      showToast('Please assign this lead to a Sales Person (Lead assignment is mandatory)', 'error');
      if (formSalesPerson) {
        formSalesPerson.focus();
        formSalesPerson.classList.add('input-error');
      }
      return;
    }

    // 2. Mandatory Lead Stage
    if (!stage) {
      showToast('Please select a Lead Stage', 'error');
      if (formLeadStage) {
        formLeadStage.focus();
        formLeadStage.classList.add('input-error');
      }
      return;
    }

    // 3. Mandatory Feedback / Caller Remarks
    if (!notes) {
      showToast('Please enter Caller Remarks / Feedback (Feedback is mandatory for each lead)', 'error');
      if (callerNotesInput) {
        callerNotesInput.focus();
        callerNotesInput.classList.add('input-error');
      }
      return;
    }

    let scheduledTime = '';
    if (stage === 'DNP' || stage === 'Callback required') {
      scheduledTime = dnpTimeInput.value;
      if (!scheduledTime) {
        showToast(`Please select callback time for ${stage}`, 'error');
        return;
      }
    } else if (stage === 'Follow Up') {
      scheduledTime = followupDatetimeInput.value;
      if (!scheduledTime) {
        showToast('Please choose date & time for Follow Up', 'error');
        return;
      }
    } else if (stage === 'Visit Schedule') {
      scheduledTime = demoDatetimeInput.value;
      if (!scheduledTime) {
        showToast('Please specify date & time for Demo Session', 'error');
        return;
      }
    }

    let amountPaid = 0;
    let enrolledPackage = '';

    if (stage === 'Enrolled') {
      enrolledPackage = enrolledPackageInput ? enrolledPackageInput.value.trim() : '';
      if (!enrolledPackage) {
        showToast('Please select Package Name (1 Month, 3 Month, 6 Month, or Yearly)', 'error');
        return;
      }
      amountPaid = parseFloat(amountPaidInput.value || 0);
      if (!amountPaid || amountPaid <= 0) {
        showToast('Please enter the Amount Paid for Enrolled lead', 'error');
        return;
      }
    }

    // Show immediate button loader
    const modalSaveBtn = document.getElementById('modal-save-btn');
    const origBtnHtml = modalSaveBtn.innerHTML;
    modalSaveBtn.disabled = true;
    modalSaveBtn.innerHTML = '<span class="btn-spinner"></span> Saving & Syncing...';

    const statusDateVal = (formStatusDate && formStatusDate.value) ? formStatusDate.value : getTodayIST();

    const payload = {
      lead_stage: stage,
      notes: notes,
      sales_person: salesPersonVal,
      scheduled_time: scheduledTime,
      amount_paid: amountPaid,
      package: enrolledPackage,
      status_date: statusDateVal,
      agent_name: salesPersonVal !== 'Unassigned' ? salesPersonVal : 'Sales Agent'
    };

    try {
      const res = await apiFetch(`/api/leads/${leadId}`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload)
      });

      const result = await res.json();
      if (!res.ok) throw new Error(result.error || "Update failed");

      if (stage === 'Already Enrolled' || result.removed) {
        showToast('Customer marked as Already Enrolled and removed from Lead Manager.', 'info');
        playNotificationChime();
        closeLeadModal();

        // Optimistically remove customer from UI table immediately
        state.leads = state.leads.filter(l => l.id !== leadId);
        state.totalLeads = Math.max(0, state.totalLeads - 1);
        renderLeadsTable();

        fetchLeads();
        fetchStats();
        fetchNotifications();
        return;
      }

      showToast(`Lead saved & status date set to ${formatDisplayDate(statusDateVal)}!`, 'success');
      playNotificationChime();

      closeLeadModal();

      // Optimistic instant UI update
      const targetLead = state.leads.find(l => l.id === leadId);
      if (targetLead) {
        targetLead.lead_stage = stage;
        targetLead.call_done = 1;
        targetLead.sales_person = salesPersonVal;
        targetLead.status_date = statusDateVal;
        targetLead.last_updated_at = new Date().toISOString();
        renderLeadsTable();
      }

      localStorage.setItem('tida_active_sales_person', salesPersonVal);

      fetchLeads();
      fetchStats();
      fetchNotifications();
    } catch (err) {
      console.error("Save error:", err);
      showToast('Error saving lead: ' + err.message, 'error');
    } finally {
      modalSaveBtn.disabled = false;
      modalSaveBtn.innerHTML = origBtnHtml;
    }
  });

  // Dynamic Auto-Assignment on Remarks input and realtime error clearing
  if (callerNotesInput) {
    callerNotesInput.addEventListener('input', () => {
      callerNotesInput.classList.remove('input-error');
      // If user enters remarks and sales person is unassigned, auto-assign to active user
      if (formSalesPerson && (!formSalesPerson.value || formSalesPerson.value.toLowerCase() === 'unassigned')) {
        const activeSp = getActiveSalesPerson();
        if (activeSp) {
          formSalesPerson.value = activeSp;
          formSalesPerson.classList.remove('input-error');
        } else {
          formSalesPerson.classList.add('input-error');
        }
      }
    });
  }

  if (formSalesPerson) {
    formSalesPerson.addEventListener('change', () => {
      formSalesPerson.classList.remove('input-error');
      if (formSalesPerson.value && formSalesPerson.value.toLowerCase() !== 'unassigned') {
        localStorage.setItem('tida_active_sales_person', formSalesPerson.value);
      }
    });
  }

  if (formLeadStage) {
    formLeadStage.addEventListener('change', () => {
      formLeadStage.classList.remove('input-error');
    });
  }

  // Search
  let searchTimeout = null;
  globalSearch.addEventListener('input', (e) => {
    const val = e.target.value.trim();
    state.paymentStatus = 'all';
    clearSearchBtn.style.display = val ? 'block' : 'none';
    clearTimeout(searchTimeout);
    searchTimeout = setTimeout(() => {
      state.search = val;
      state.currentPage = 1;
      fetchLeads();
      fetchStats();
    }, 300);
  });

  clearSearchBtn.addEventListener('click', () => {
    globalSearch.value = '';
    clearSearchBtn.style.display = 'none';
    state.search = '';
    state.paymentStatus = 'all';
    state.currentPage = 1;
    fetchLeads();
    fetchStats();
  });

  // Remove / Clear All Filters Button
  if (btnClearAllFilters) {
    btnClearAllFilters.addEventListener('click', () => {
      // 1. Reset search
      if (globalSearch) globalSearch.value = '';
      if (clearSearchBtn) clearSearchBtn.style.display = 'none';
      state.search = '';

      // 2. Reset stage & sub-filters
      state.stage = 'all';
      if (filterStage) filterStage.value = 'all';
      activateStageChip('all');
      clearActiveMetricCards();

      // 3. Reset dropdown filters
      state.city = '';
      if (filterCity) filterCity.value = '';

      state.program = '';
      if (filterProgram) filterProgram.value = '';

      state.salesPerson = '';
      if (filterSalesPerson) filterSalesPerson.value = '';

      state.source = 'all';
      if (filterSource) filterSource.value = 'all';

      state.school = '';
      if (filterSchool) filterSchool.value = '';

      state.center = '';
      if (filterCenter) filterCenter.value = '';

      // 4. Reset date filters
      state.datePreset = 'all';
      if (filterDatePreset) filterDatePreset.value = 'all';
      state.startDate = '';
      state.endDate = '';
      if (filterDateFrom) filterDateFrom.value = '';
      if (filterDateTo) filterDateTo.value = '';
      if (customDateBox) customDateBox.style.display = 'none';

      // 5. Reset payment status & pagination
      state.paymentStatus = 'all';
      state.hasPaid = false;
      state.currentPage = 1;

      // 6. Reset table title to current mode
      if (tableModeTitle) {
        if (state.callStatus === 'new') {
          tableModeTitle.textContent = 'New Numbers (Uncalled Leads)';
        } else if (state.callStatus === 'completed') {
          tableModeTitle.textContent = 'Completed Numbers (Called Leads)';
        } else {
          tableModeTitle.textContent = 'All Numbers (Entire Database)';
        }
      }

      fetchLeads();
      fetchStats();
      showToast('All filters have been removed', 'info');
    });
  }

  // Dropdown filters
  if (filterSource) {
    filterSource.addEventListener('change', (e) => {
      const val = e.target.value;
      state.source = val;
      if (val === 'Pending Payment') {
        state.paymentStatus = 'pending';
        state.hasPaid = false;
        tableModeTitle.textContent = state.search ? `Pending Payments: "${state.search}"` : 'Pending Payments (Unpaid)';
      } else if (val === 'Complete Payment') {
        state.paymentStatus = 'complete';
        state.hasPaid = true;
        tableModeTitle.textContent = state.search ? `Completed Payments: "${state.search}"` : 'Completed Payments (Enrolled)';
      } else if (val === 'all_pending_category') {
        state.paymentStatus = 'all';
        state.hasPaid = false;
        tableModeTitle.textContent = state.search ? `All Pending Payment Category: "${state.search}"` : 'All Pending Payment Category Leads';
      } else if (val === 'Website Leads') {
        state.paymentStatus = 'all';
        state.hasPaid = false;
        tableModeTitle.textContent = state.search ? `Website Leads: "${state.search}"` : 'Website Leads';
      } else if (val === 'Fitness Tests Done') {
        state.paymentStatus = 'all';
        state.hasPaid = false;
        tableModeTitle.textContent = state.search ? `Fitness Tests Done: "${state.search}"` : 'Fitness Tests Done';
      } else {
        state.paymentStatus = 'all';
        state.hasPaid = false;
        tableModeTitle.textContent = state.search ? `Search Results: "${state.search}"` : 'All Leads';
      }
      updateCenterFilterVisibility();
      state.currentPage = 1;
      fetchLeads();
      fetchStats();
    });
  }

  // Date Filter & Custom Range
  if (filterDatePreset) {
    filterDatePreset.addEventListener('change', (e) => {
      const val = e.target.value;
      state.datePreset = val;
      state.currentPage = 1;

      if (val === 'custom') {
        if (customDateBox) customDateBox.style.display = 'flex';
        if (state.startDate && state.endDate) {
          fetchLeads();
          fetchStats();
        }
      } else {
        if (customDateBox) customDateBox.style.display = 'none';
        state.startDate = '';
        state.endDate = '';
        if (filterDateFrom) filterDateFrom.value = '';
        if (filterDateTo) filterDateTo.value = '';
        fetchLeads();
        fetchStats();
      }
    });
  }

  if (applyCustomDateBtn) {
    applyCustomDateBtn.addEventListener('click', () => {
      const fromVal = filterDateFrom ? filterDateFrom.value : '';
      const toVal = filterDateTo ? filterDateTo.value : '';
      if (!fromVal && !toVal) {
        showToast('Please select at least a From or To date', 'warning');
        return;
      }
      state.datePreset = 'custom';
      state.startDate = fromVal;
      state.endDate = toVal;
      state.currentPage = 1;
      fetchLeads();
      fetchStats();
    });
  }

  if (clearCustomDateBtn) {
    clearCustomDateBtn.addEventListener('click', () => {
      if (filterDateFrom) filterDateFrom.value = '';
      if (filterDateTo) filterDateTo.value = '';
      state.datePreset = 'all';
      state.startDate = '';
      state.endDate = '';
      if (filterDatePreset) filterDatePreset.value = 'all';
      if (customDateBox) customDateBox.style.display = 'none';
      state.currentPage = 1;
      fetchLeads();
      fetchStats();
    });
  }

  if (filterDateFrom) {
    filterDateFrom.addEventListener('change', () => {
      if (filterDateFrom.value && filterDateTo && filterDateTo.value && applyCustomDateBtn) {
        applyCustomDateBtn.click();
      }
    });
    filterDateFrom.addEventListener('keypress', (e) => {
      if (e.key === 'Enter') applyCustomDateBtn.click();
    });
  }

  if (filterDateTo) {
    filterDateTo.addEventListener('change', () => {
      if (filterDateFrom && filterDateFrom.value && filterDateTo.value && applyCustomDateBtn) {
        applyCustomDateBtn.click();
      }
    });
    filterDateTo.addEventListener('keypress', (e) => {
      if (e.key === 'Enter') applyCustomDateBtn.click();
    });
  }

  if (filterCity) {
    filterCity.addEventListener('change', (e) => {
      state.city = e.target.value;
      state.currentPage = 1;
      fetchLeads();
      fetchStats();
    });
  }

  filterProgram.addEventListener('change', (e) => {
    state.program = e.target.value;
    state.currentPage = 1;
    fetchLeads();
    fetchStats();
  });

  itemsPerPage.addEventListener('change', (e) => {
    state.limit = parseInt(e.target.value);
    state.currentPage = 1;
    fetchLeads();
  });

  // Pagination Handlers
  prevPageBtn.addEventListener('click', () => {
    if (state.currentPage > 1) {
      state.currentPage--;
      fetchLeads();
      window.scrollTo({ top: 180, behavior: 'smooth' });
    }
  });

  nextPageBtn.addEventListener('click', () => {
    if (state.currentPage < state.totalPages) {
      state.currentPage++;
      fetchLeads();
      window.scrollTo({ top: 180, behavior: 'smooth' });
    }
  });

  // Drawer Controls & Search / Filter Listeners
  function openNotificationDrawer() {
    if (notifDrawer) notifDrawer.classList.add('open');
    if (notifDrawerBackdrop) notifDrawerBackdrop.style.display = 'block';
    updateNotifFilterOptions();
    fetchNotifications();
    setTimeout(() => {
      if (notifSearchInput) notifSearchInput.focus();
    }, 200);
  }

  function closeNotificationDrawer() {
    if (notifDrawer) notifDrawer.classList.remove('open');
    if (notifDrawerBackdrop) notifDrawerBackdrop.style.display = 'none';
  }

  if (notifToggleBtn) {
    notifToggleBtn.addEventListener('click', () => {
      if (notifDrawer && notifDrawer.classList.contains('open')) {
        closeNotificationDrawer();
      } else {
        openNotificationDrawer();
      }
    });
  }

  if (closeDrawerBtn) {
    closeDrawerBtn.addEventListener('click', closeNotificationDrawer);
  }

  if (notifDrawerBackdrop) {
    notifDrawerBackdrop.addEventListener('click', closeNotificationDrawer);
  }

  if (notifSearchInput) {
    notifSearchInput.addEventListener('input', () => {
      renderNotificationList();
    });
  }

  if (notifSearchClear) {
    notifSearchClear.addEventListener('click', () => {
      if (notifSearchInput) {
        notifSearchInput.value = '';
        notifSearchInput.focus();
      }
      renderNotificationList();
    });
  }

  if (notifFilterSales) {
    notifFilterSales.addEventListener('change', () => {
      renderNotificationList();
    });
  }

  if (notifFilterStatus) {
    notifFilterStatus.addEventListener('change', () => {
      renderNotificationList();
    });
  }

  // Drawer Date Tabs Event Listeners (Today, Overdue, Upcoming, All)
  const notifDateTabs = document.querySelectorAll('.notif-date-tab');
  notifDateTabs.forEach(tab => {
    tab.addEventListener('click', () => {
      notifDateTabs.forEach(t => t.classList.remove('active'));
      tab.classList.add('active');
      const dateVal = tab.getAttribute('data-date') || 'today';
      fetchNotifications(dateVal);
    });
  });

  if (notifResetFiltersBtn) {
    notifResetFiltersBtn.addEventListener('click', () => {
      if (notifSearchInput) notifSearchInput.value = '';
      if (notifFilterSales) notifFilterSales.value = '';
      if (notifFilterStatus) notifFilterStatus.value = '';
      notifDateTabs.forEach(t => {
        if (t.getAttribute('data-date') === 'today') t.classList.add('active');
        else t.classList.remove('active');
      });
      fetchNotifications('today');
      if (notifSearchInput) notifSearchInput.focus();
    });
  }

  window.addEventListener('keydown', (e) => {
    if (e.key === 'Escape') {
      if (leadModal && leadModal.style.display === 'flex') {
        closeLeadModal();
      }
      if (notifDrawer && notifDrawer.classList.contains('open')) {
        closeNotificationDrawer();
      }
    }
  });

  if (soundToggle) {
    soundToggle.addEventListener('change', (e) => {
      setNotificationsMuted(!e.target.checked, true);
    });
  }

  // Safe Backdrop Click Dismissal & Modal Closures
  if (leadModal) {
    leadModal.addEventListener('mousedown', (e) => {
      leadModalMousedownOnBackdrop = (e.target === leadModal);
    });

    leadModal.addEventListener('click', (e) => {
      // Must be a direct click on backdrop, where mousedown also occurred on backdrop
      if (e.target !== leadModal || !leadModalMousedownOnBackdrop) {
        leadModalMousedownOnBackdrop = false;
        return;
      }
      leadModalMousedownOnBackdrop = false;

      // Cooldown guard: ignore backdrop clicks within 500ms of opening
      if (Date.now() - leadModalOpenedAt < 500) {
        return;
      }

      // Remarks protection: do not silently discard typed remarks on accidental backdrop click
      if (callerNotesInput && callerNotesInput.value.trim().length > 0) {
        if (!confirm('You have entered remarks. Are you sure you want to discard them and close?')) {
          return;
        }
      }

      closeLeadModal();
    });

    const leadModalBox = leadModal.querySelector('.modal-box');
    if (leadModalBox) {
      leadModalBox.addEventListener('click', (e) => {
        e.stopPropagation();
      });
    }
  }

  if (modalCloseBtn) {
    modalCloseBtn.addEventListener('click', (e) => {
      e.preventDefault();
      e.stopPropagation();
      closeLeadModal();
    });
  }

  if (modalCancelBtn) {
    modalCancelBtn.addEventListener('click', (e) => {
      e.preventDefault();
      e.stopPropagation();
      closeLeadModal();
    });
  }

  if (editsModal) {
    editsModal.addEventListener('click', (e) => {
      if (e.target === editsModal) editsModal.style.display = 'none';
    });
  }

  if (gsheetModal) {
    gsheetModal.addEventListener('click', (e) => {
      if (e.target === gsheetModal) gsheetModal.style.display = 'none';
    });
  }

  // View main_edits Log
  if (viewEditsBtn) {
    viewEditsBtn.addEventListener('click', async () => {
      if (toolsDropdownWrapper) toolsDropdownWrapper.classList.remove('open');
      editsModal.style.display = 'flex';
      editsTbody.innerHTML = `<tr><td colspan="8" class="loading-state"><div class="spinner"></div><span>Loading edits trail...</span></td></tr>`;

      try {
        const res = await apiFetch('/api/edits');
        const edits = await res.json();

        if (edits.length === 0) {
          editsTbody.innerHTML = `<tr><td colspan="8" class="text-center" style="padding: 2rem;">No edits logged yet.</td></tr>`;
          return;
        }

        let html = '';
        edits.forEach(e => {
          const d = new Date(e.edited_at);
          const timeStr = isNaN(d.getTime()) ? e.edited_at : d.toLocaleString([], { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' });
          html += `
            <tr>
              <td style="font-size: 0.775rem; color: var(--text-muted);">${timeStr}</td>
              <td><strong>${escapeHtml(e.lead_name)}</strong></td>
              <td>${escapeHtml(cleanPhone(e.phone_number))}</td>
              <td>${escapeHtml(e.city)}</td>
              <td><span class="stage-tag ${escapeHtml(e.previous_stage || '').replace(/\s+/g, '-')}">${escapeHtml(e.previous_stage || 'New')}</span></td>
              <td><span class="stage-tag ${escapeHtml(e.new_stage || '').replace(/\s+/g, '-')}">${escapeHtml(e.new_stage)}</span></td>
              <td>${e.amount_paid > 0 ? `<strong>₹${e.amount_paid}</strong>` : (e.scheduled_time ? `⏱️ ${formatDateTimeDisplay(e.scheduled_time)}` : '-')}</td>
              <td style="font-size: 0.8rem;">${escapeHtml(e.notes || '-')}</td>
            </tr>
          `;
        });
        editsTbody.innerHTML = html;
      } catch (err) {
        editsTbody.innerHTML = `<tr><td colspan="8" style="color: #dc2626; text-align: center;">Failed to load edits log.</td></tr>`;
      }
    });
  }

  if (editsModalCloseBtn) {
    editsModalCloseBtn.addEventListener('click', () => {
      editsModal.style.display = 'none';
    });
  }

  // Google Sheet Sync
  syncGsheetBtn.addEventListener('click', async () => {
    if (toolsDropdownWrapper) toolsDropdownWrapper.classList.remove('open');
    syncGsheetBtn.classList.add('syncing');
    showToast('Syncing with Supabase Cloud Database...', 'info');

    try {
      const res = await apiFetch('/api/sync-google-sheet', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({})
      });
      const result = await res.json();
      syncGsheetBtn.classList.remove('syncing');

      if (result.success) {
        showToast(result.message || 'Synced successfully!', 'success');
        fetchSalesPersons();
        fetchLeads();
        fetchStats();
      } else {
        showToast('Sync warning: ' + (result.error || 'Check internet'), 'error');
      }
    } catch (err) {
      syncGsheetBtn.classList.remove('syncing');
      showToast('Sync failed: ' + err.message, 'error');
    }
  });

  // Export Excel
  if (exportExcelBtn) {
    exportExcelBtn.addEventListener('click', () => {
      if (toolsDropdownWrapper) toolsDropdownWrapper.classList.remove('open');
      showToast('Downloading Excel workbook with Main & main_edits sheets...', 'info');
      const expToken = localStorage.getItem('tida_auth_token'); window.location.href = '/api/export-excel' + (expToken ? '?auth_token=' + encodeURIComponent(expToken) : '');
    });
  }

  // Update Download Excel Button Tooltip with filtered count
  function updateDownloadExcelBtn() {
    if (btnDownloadFilteredExcel) {
      const count = state.totalLeads || 0;
      btnDownloadFilteredExcel.title = `Download ${count} filtered leads in Excel sheet (.xlsx)`;
    }
  }

  // Download Filtered Excel Button Click Handler
  if (btnDownloadFilteredExcel) {
    btnDownloadFilteredExcel.addEventListener('click', async () => {
      if (state.totalLeads === 0) {
        showToast('No leads match the current filters to download.', 'warning');
        return;
      }

      const params = new URLSearchParams();
      params.append('filtered', '1');
      if (state.search) params.append('search', state.search);
      if (state.stage && state.stage !== 'all') params.append('stage', state.stage);
      if (state.callStatus && state.callStatus !== 'all') params.append('call_status', state.callStatus);
      if (state.salesPerson && state.salesPerson !== 'all') params.append('sales_person', state.salesPerson);
      if (state.source && state.source !== 'all') params.append('source', state.source);
      if (state.center) params.append('center', state.center);
      if (state.city && state.city !== 'all') params.append('city', state.city);
      if (state.program) params.append('program', state.program);
      if (state.datePreset && state.datePreset !== 'all') params.append('date_preset', state.datePreset);
      if (state.startDate) params.append('start_date', state.startDate);
      if (state.endDate) params.append('end_date', state.endDate);
      if (state.hasPaid) params.append('has_paid', '1');
      if (state.paymentStatus && state.paymentStatus !== 'all') params.append('payment_status', state.paymentStatus);

      const originalHtml = btnDownloadFilteredExcel.innerHTML;
      btnDownloadFilteredExcel.disabled = true;
      btnDownloadFilteredExcel.innerHTML = `
        <div style="width:14px; height:14px; border:2px solid #fff; border-top-color:transparent; border-radius:50%; animation:spin 0.6s linear infinite; display:inline-block;"></div>
        <span>Downloading...</span>
      `;

      showToast(`Preparing Excel sheet for ${state.totalLeads} filtered leads...`, 'info');

      try {
        const token = localStorage.getItem('tida_auth_token');
        if (token) {
          params.append('auth_token', token);
        }
        const res = await apiFetch(`/api/export-excel?${params.toString()}`);
        if (!res.ok) {
          throw new Error(`Server returned ${res.status}`);
        }
        const blob = await res.blob();
        const url = window.URL.createObjectURL(blob);
        const a = document.createElement('a');
        a.href = url;
        const nowStr = new Date().toISOString().slice(0, 10);
        a.download = `TIDA_Filtered_Leads_${nowStr}.xlsx`;
        document.body.appendChild(a);
        a.click();
        a.remove();
        window.URL.revokeObjectURL(url);
        showToast('Filtered Excel sheet downloaded successfully!', 'success');
      } catch (err) {
        console.error('Error downloading filtered Excel:', err);
        showToast('Failed to download Excel: ' + err.message, 'error');
      } finally {
        btnDownloadFilteredExcel.disabled = false;
        btnDownloadFilteredExcel.innerHTML = originalHtml;
      }
    });
  }

  // Backup SQLite Database (.db)
  const backupDbBtn = document.getElementById('backup-db-btn');
  if (backupDbBtn) {
    backupDbBtn.addEventListener('click', () => {
      if (toolsDropdownWrapper) toolsDropdownWrapper.classList.remove('open');
      showToast('Downloading SQLite database backup (.db)...', 'info');
      const expToken = localStorage.getItem('tida_auth_token');
      window.location.href = '/api/backup-db' + (expToken ? '?auth_token=' + encodeURIComponent(expToken) : '');
    });
  }

  // Google Sheet Webhook Setup Modal
  const gsheetScriptCodeEl = document.getElementById('gsheet-script-code');
  const btnCopyGsheetCode = document.getElementById('btn-copy-gsheet-code');
  const btnPushAllGsheet = document.getElementById('btn-push-all-gsheet');
  const pushGsheetStatus = document.getElementById('push-gsheet-status');

  const gsheetAppsScriptCode = `function doPost(e) {
  try {
    var data = JSON.parse(e.postData.contents);
    var ss = SpreadsheetApp.getActiveSpreadsheet();
    var mainSheet = ss.getSheetByName('Main') || ss.getSheets()[0];

        // 1. Save or Update Login Credentials in 'Credentials' Sheet
    if (data.action === 'save_credentials') {
      var credSheet = ss.getSheetByName('Credentials');
      if (!credSheet) {
        credSheet = ss.insertSheet('Credentials');
        credSheet.appendRow(['Email / User ID', 'Password', 'Role', 'Last Updated']);
        credSheet.getRange(1, 1, 1, 4).setBackground('#1E293B').setFontColor('#FFFFFF').setFontWeight('bold');
      }
      var credData = credSheet.getDataRange().getValues();
      var foundRow = -1;
      for (var c = 1; c < credData.length; c++) {
        if (String(credData[c][0]).toLowerCase().trim() === String(data.email).toLowerCase().trim()) {
          foundRow = c + 1;
          break;
        }
      }
      if (foundRow > 0) {
        credSheet.getRange(foundRow, 2).setValue(data.password);
        credSheet.getRange(foundRow, 3).setValue(data.role || 'Admin');
        credSheet.getRange(foundRow, 4).setValue(data.updated_at || new Date().toISOString());
      } else {
        credSheet.appendRow([data.email, data.password, data.role || 'Admin', data.updated_at || new Date().toISOString()]);
      }
      return ContentService.createTextOutput(JSON.stringify({status: 'success', message: 'Credentials saved'})).setMimeType(ContentService.MimeType.JSON);
    }

    // 2. Save Imported Leads directly into the 'Main' Sheet
    if (data.action === 'batch_import' && data.leads && data.leads.length > 0) {
      for (var i = 0; i < data.leads.length; i++) {
        var l = data.leads[i];
        var leadId = l.id || ('lead_' + new Date().getTime() + '_' + i);
        var createdTime = l.created_time || new Date().toISOString();
        var prog = l.training_program || l.sport || '';
        var slotOrPackage = l.package || l.time_slot || '';
        if (l.amount && String(slotOrPackage).indexOf('₹') === -1) {
          slotOrPackage = slotOrPackage ? (slotOrPackage + ' (₹' + l.amount + ')') : ('₹' + l.amount);
        }
        var name = l.full_name || '';
        var phone = l.phone_number || '';
        var city = l.city || l.center || '';
        var email = l.email || '';
        var stage = l.lead_stage || 'New Lead';
        var remarks = l.detailed_remarks || '';
        if (l.center && remarks.indexOf(l.center) === -1) {
          remarks = (remarks ? (remarks + ' | ') : '') + 'Center: ' + l.center;
        }
        if (l.lead_source) {
          remarks = (remarks ? (remarks + ' | ') : '') + 'Source: ' + l.lead_source;
        }

        mainSheet.appendRow([
          leadId, createdTime, '', 'Import - ' + (l.lead_source || 'CSV'), '', '', '', '', '', '',
          'FALSE', 'CSV Import', prog, slotOrPackage, name, phone, city, email, stage, remarks,
          l.sales_person || '', l.lead_source || 'Import'
        ]);
      }
      return ContentService.createTextOutput(JSON.stringify({status: 'success', count: data.leads.length})).setMimeType(ContentService.MimeType.JSON);
    }

    // 2. Audit Trail Log in 'main_edits'
    var editSheet = ss.getSheetByName('main_edits');
    if (!editSheet) {
      editSheet = ss.insertSheet('main_edits');
      editSheet.appendRow([
        'Timestamp', 'Lead ID', 'Lead Name', 'Phone Number', 'City',
        'Previous Stage', 'New Stage', 'Scheduled Time', 'Amount Paid', 'Notes', 'Edited By'
      ]);
      editSheet.getRange(1, 1, 1, 11).setBackground('#0b2c5f').setFontColor('#FFFFFF').setFontWeight('bold');
    }

    if (data.lead_id || data.lead_name) {
      editSheet.appendRow([
        data.edited_at || new Date().toISOString(), data.lead_id || '', data.lead_name || '',
        data.phone_number || '', data.city || '', data.previous_stage || '', data.new_stage || '',
        data.scheduled_time || '', data.amount_paid || 0, data.notes || '', data.edited_by || 'Sales Agent'
      ]);
    }

    // 3. Update Existing Lead in 'Main' Sheet
    if (mainSheet && (data.lead_id || data.phone_number)) {
      var dataRange = mainSheet.getDataRange().getValues();
      for (var k = 1; k < dataRange.length; k++) {
        var rowId = String(dataRange[k][0]).trim();
        var rowPhone = String(dataRange[k][15]).trim().replace(/[^0-9]/g, '');
        var matchPhone = String(data.phone_number || '').trim().replace(/[^0-9]/g, '');

        if (rowId === String(data.lead_id).trim() || (matchPhone && rowPhone.indexOf(matchPhone.slice(-10)) !== -1)) {
          if (data.new_stage) mainSheet.getRange(k + 1, 19).setValue(data.new_stage);
          if (data.notes) {
            var existing = dataRange[k][19] || '';
            mainSheet.getRange(k + 1, 20).setValue('[' + new Date().toLocaleDateString() + ' ' + data.new_stage + ']: ' + data.notes + '\\n' + existing);
          }
          break;
        }
      }
    }

    return ContentService.createTextOutput(JSON.stringify({status: 'success'})).setMimeType(ContentService.MimeType.JSON);
  } catch (err) {
    return ContentService.createTextOutput(JSON.stringify({status: 'error', message: err.toString()})).setMimeType(ContentService.MimeType.JSON);
  }
}`;

  if (gsheetSetupBtn) {
    gsheetSetupBtn.addEventListener('click', async () => {
      if (toolsDropdownWrapper) toolsDropdownWrapper.classList.remove('open');
      gsheetModal.style.display = 'flex';
      if (gsheetScriptCodeEl) gsheetScriptCodeEl.textContent = gsheetAppsScriptCode;
      try {
        const configRes = await apiFetch('/api/config');
        const configData = await configRes.json();
        webhookUrlInput.value = configData.gsheet_webhook_url || '';
      } catch (e) {
        console.warn("Config load error:", e);
      }
    });
  }

  if (btnCopyGsheetCode) {
    btnCopyGsheetCode.addEventListener('click', () => {
      navigator.clipboard.writeText(gsheetAppsScriptCode).then(() => {
        showToast('Google Apps Script copied to clipboard!', 'success');
      }).catch(() => {
        showToast('Please select and copy the script manually', 'info');
      });
    });
  }

  if (btnPushAllGsheet) {
    btnPushAllGsheet.addEventListener('click', async () => {
      btnPushAllGsheet.disabled = true;
      if (pushGsheetStatus) pushGsheetStatus.textContent = 'Pushing to Google Sheet...';
      try {
        const res = await apiFetch('/api/push-all-to-gsheet', { method: 'POST' });
        const data = await res.json();
        btnPushAllGsheet.disabled = false;
        if (data.success) {
          if (pushGsheetStatus) pushGsheetStatus.textContent = `✓ Pushed ${data.count} leads to Google Sheet!`;
          showToast(data.message, 'success');
        } else {
          if (pushGsheetStatus) pushGsheetStatus.textContent = 'Push failed: ' + (data.error || 'Error');
          showToast('Push failed: ' + (data.error || 'Check internet'), 'error');
        }
      } catch (err) {
        btnPushAllGsheet.disabled = false;
        if (pushGsheetStatus) pushGsheetStatus.textContent = 'Network error';
        showToast('Network error while pushing to Google Sheet', 'error');
      }
    });
  }

  if (gsheetModalCloseBtn) {
    gsheetModalCloseBtn.addEventListener('click', () => {
      gsheetModal.style.display = 'none';
      if (pushGsheetStatus) pushGsheetStatus.textContent = '';
    });
  }

  // =========================================================================
  // User Management & Role-Based Access Control (Admin View)
  // =========================================================================
  const userMgmtModal = document.getElementById('user-mgmt-modal');
  const userMgmtMenuBtn = document.getElementById('user-mgmt-menu-btn');
  const userMgmtModalCloseBtn = document.getElementById('user-mgmt-modal-close-btn');
  const createUserForm = document.getElementById('create-user-form');
  const newUserSpSelect = document.getElementById('new-user-sp-select');
  const btnToggleNewSp = document.getElementById('btn-toggle-new-sp');
  const btnCancelNewSp = document.getElementById('btn-cancel-new-sp');
  const newSpNameInput = document.getElementById('new-sp-name-input');
  const spSelectWrapper = document.getElementById('sp-select-wrapper');
  const newSpInputWrapper = document.getElementById('new-sp-input-wrapper');
  const newUserEmail = document.getElementById('new-user-email');
  const newUserPassword = document.getElementById('new-user-password');
  const btnToggleNewUserPwd = document.getElementById('btn-toggle-new-user-pwd');
  const btnRefreshUsersList = document.getElementById('btn-refresh-users-list');
  const usersMgmtTbody = document.getElementById('users-mgmt-tbody');
  const userMgmtCount = document.getElementById('user-mgmt-count');

  let isNewSpMode = false;

  function openUserMgmtModal() {
    if (toolsDropdownWrapper) toolsDropdownWrapper.classList.remove('open');
    if (userMgmtModal) userMgmtModal.style.display = 'flex';
    populateUserMgmtSpDropdown();
    fetchAndRenderUsers();
  }

  function closeUserMgmtModal() {
    if (userMgmtModal) userMgmtModal.style.display = 'none';
  }

  function populateUserMgmtSpDropdown() {
    if (!newUserSpSelect) return;
    const validSalesPersons = (state.salesPersons || []).filter(sp => isValidSalesPersonName(sp.name));
    let opts = '<option value="" disabled selected>-- Select Sales Person --</option>';
    validSalesPersons.forEach(sp => {
      opts += `<option value="${escapeHtml(sp.name)}">${escapeHtml(sp.name)}</option>`;
    });
    newUserSpSelect.innerHTML = opts;
  }

  async function fetchAndRenderUsers() {
    if (!usersMgmtTbody) return;
    usersMgmtTbody.innerHTML = '<tr><td colspan="7" class="loading-state"><div class="spinner"></div><span>Loading users...</span></td></tr>';
    try {
      const res = await apiFetch('/api/users');
      if (!res.ok) throw new Error("Failed to load users");
      const users = await res.json();
      if (userMgmtCount) userMgmtCount.textContent = users.length;

      if (!users.length) {
        usersMgmtTbody.innerHTML = '<tr><td colspan="7" class="text-center" style="padding:1.5rem;">No user accounts found.</td></tr>';
        return;
      }

      let html = '';
      users.forEach(u => {
        const isAdmin = (u.role || '').toLowerCase() === 'admin';
        const isMainAdmin = (u.email.toLowerCase() === 'info@tidasports.com');
        const roleBadge = isAdmin 
          ? '<span class="user-badge-role admin">👑 Admin</span>' 
          : '<span class="user-badge-role sales">👤 Sales Person</span>';
        const statusBadge = (u.is_active !== 0)
          ? '<span class="user-status-pill active">● Active</span>'
          : '<span class="user-status-pill inactive">● Inactive</span>';
        const dateStr = u.created_at ? formatDisplayDate(u.created_at.slice(0, 10)) : '-';

        html += `
          <tr>
            <td>
              <div style="font-weight:700; color:var(--text-main); font-size:0.875rem;">${escapeHtml(u.name || u.sales_person_name || 'User')}</div>
            </td>
            <td>
              <span style="font-family:monospace; font-size:0.8rem; color:#475569;">${escapeHtml(u.email)}</span>
            </td>
            <td>${roleBadge}</td>
            <td>
              <strong style="color:#0b2c5f; font-size:0.85rem;">${escapeHtml(u.sales_person_name || (isAdmin ? 'All' : '-'))}</strong>
            </td>
            <td>${statusBadge}</td>
            <td style="font-size:0.75rem; color:#64748b;">${dateStr}</td>
            <td style="text-align:right; white-space:nowrap;">
              <button type="button" class="btn btn-outline btn-sm btn-change-pwd-user" data-user-id="${u.id}" data-user-email="${escapeHtml(u.email)}" title="Reset / Change Password" style="padding:0.25rem 0.55rem; font-size:0.75rem;">
                🔑 Password
              </button>
              ${!isMainAdmin ? `
                <button type="button" class="btn btn-outline btn-sm btn-toggle-status-user" data-user-id="${u.id}" data-user-active="${u.is_active !== 0 ? '1' : '0'}" title="${u.is_active !== 0 ? 'Deactivate' : 'Activate'}" style="padding:0.25rem 0.55rem; font-size:0.75rem;">
                  ${u.is_active !== 0 ? '⏸ Deactivate' : '▶ Activate'}
                </button>
                <button type="button" class="btn btn-outline btn-sm btn-delete-user" data-user-id="${u.id}" data-user-email="${escapeHtml(u.email)}" title="Delete user" style="padding:0.25rem 0.55rem; font-size:0.75rem; color:#dc2626; border-color:#fecaca;">
                  🗑️
                </button>
              ` : `
                <span style="font-size:0.72rem; color:#64748b; font-weight:600; padding:0 0.4rem;">Primary</span>
              `}
            </td>
          </tr>
        `;
      });
      usersMgmtTbody.innerHTML = html;

      // Attach row action listeners
      usersMgmtTbody.querySelectorAll('.btn-change-pwd-user').forEach(b => {
        b.addEventListener('click', async () => {
          const userId = b.getAttribute('data-user-id');
          const email = b.getAttribute('data-user-email');
          const newPwd = prompt(`Enter new password for ${email} (min 6 characters):`);
          if (newPwd === null) return;
          if (newPwd.trim().length < 6) {
            showToast('Password must be at least 6 characters', 'error');
            return;
          }
          try {
            const upRes = await apiFetch(`/api/users/${userId}`, {
              method: 'PUT',
              headers: { 'Content-Type': 'application/json' },
              body: JSON.stringify({ password: newPwd.trim() })
            });
            const upData = await upRes.json();
            if (upRes.ok && upData.success) {
              showToast(`Password updated for ${email}`, 'success');
            } else {
              showToast(upData.error || 'Failed to update password', 'error');
            }
          } catch (err) {
            showToast('Error updating password', 'error');
          }
        });
      });

      usersMgmtTbody.querySelectorAll('.btn-toggle-status-user').forEach(b => {
        b.addEventListener('click', async () => {
          const userId = b.getAttribute('data-user-id');
          const currentActive = b.getAttribute('data-user-active') === '1';
          const newActive = currentActive ? 0 : 1;
          try {
            const upRes = await apiFetch(`/api/users/${userId}`, {
              method: 'PUT',
              headers: { 'Content-Type': 'application/json' },
              body: JSON.stringify({ is_active: newActive })
            });
            if (upRes.ok) {
              showToast(newActive ? 'Account activated' : 'Account deactivated', 'info');
              fetchAndRenderUsers();
            }
          } catch (err) {
            showToast('Error changing account status', 'error');
          }
        });
      });

      usersMgmtTbody.querySelectorAll('.btn-delete-user').forEach(b => {
        b.addEventListener('click', async () => {
          const userId = b.getAttribute('data-user-id');
          const email = b.getAttribute('data-user-email');
          if (!confirm(`Are you sure you want to permanently delete the account for ${email}?`)) {
            return;
          }
          try {
            const delRes = await apiFetch(`/api/users/${userId}`, { method: 'DELETE' });
            const delData = await delRes.json();
            if (delRes.ok && delData.success) {
              showToast(`Account ${email} deleted`, 'success');
              fetchAndRenderUsers();
            } else {
              showToast(delData.error || 'Failed to delete user', 'error');
            }
          } catch (err) {
            showToast('Error deleting account', 'error');
          }
        });
      });

    } catch (err) {
      usersMgmtTbody.innerHTML = `<tr><td colspan="7" class="text-center" style="padding:1.5rem; color:#dc2626;">Error loading users: ${escapeHtml(err.message)}</td></tr>`;
    }
  }

  // Toggle New Sales Person input vs dropdown
  if (btnToggleNewSp) {
    btnToggleNewSp.addEventListener('click', () => {
      isNewSpMode = true;
      if (spSelectWrapper) spSelectWrapper.style.display = 'none';
      if (newSpInputWrapper) newSpInputWrapper.style.display = 'block';
      if (newSpNameInput) newSpNameInput.focus();
    });
  }

  if (btnCancelNewSp) {
    btnCancelNewSp.addEventListener('click', () => {
      isNewSpMode = false;
      if (newSpInputWrapper) newSpInputWrapper.style.display = 'none';
      if (spSelectWrapper) spSelectWrapper.style.display = 'block';
      if (newSpNameInput) newSpNameInput.value = '';
    });
  }

  if (btnToggleNewUserPwd && newUserPassword) {
    btnToggleNewUserPwd.addEventListener('click', () => {
      const isPwd = newUserPassword.type === 'password';
      newUserPassword.type = isPwd ? 'text' : 'password';
    });
  }

  if (createUserForm) {
    createUserForm.addEventListener('submit', async (e) => {
      e.preventDefault();
      const email = (newUserEmail ? newUserEmail.value : '').trim().toLowerCase();
      const password = (newUserPassword ? newUserPassword.value : '').trim();
      const role = document.querySelector('input[name="new-user-role"]:checked')?.value || 'Sales Person';

      let salesPersonName = '';
      if (isNewSpMode) {
        salesPersonName = (newSpNameInput ? newSpNameInput.value : '').trim();
      } else {
        salesPersonName = (newUserSpSelect ? newUserSpSelect.value : '').trim();
      }

      if (!email) {
        showToast('Please enter an email address', 'error');
        if (newUserEmail) newUserEmail.focus();
        return;
      }
      if (!password || password.length < 6) {
        showToast('Password must be at least 6 characters', 'error');
        if (newUserPassword) newUserPassword.focus();
        return;
      }
      if (role === 'Sales Person' && !salesPersonName) {
        showToast('Please select or enter a Sales Person name', 'error');
        if (isNewSpMode && newSpNameInput) newSpNameInput.focus();
        else if (newUserSpSelect) newUserSpSelect.focus();
        return;
      }

      const submitBtn = document.getElementById('btn-submit-create-user');
      if (submitBtn) {
        submitBtn.disabled = true;
        submitBtn.textContent = 'Creating...';
      }

      try {
        const res = await apiFetch('/api/users', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            email,
            password,
            role,
            name: salesPersonName || email.split('@')[0],
            sales_person_name: salesPersonName || (role === 'Admin' ? 'All' : email.split('@')[0])
          })
        });

        const data = await res.json();
        if (res.ok && data.success) {
          showToast(`Account created for ${email}!`, 'success');
          createUserForm.reset();
          isNewSpMode = false;
          if (newSpInputWrapper) newSpInputWrapper.style.display = 'none';
          if (spSelectWrapper) spSelectWrapper.style.display = 'block';
          fetchSalesPersons();
          fetchAndRenderUsers();
        } else {
          showToast(data.error || 'Failed to create user', 'error');
        }
      } catch (err) {
        showToast('Error creating account: ' + err.message, 'error');
      } finally {
        if (submitBtn) {
          submitBtn.disabled = false;
          submitBtn.textContent = 'Create Account & Save';
        }
      }
    });
  }

  if (userMgmtMenuBtn) {
    userMgmtMenuBtn.addEventListener('click', openUserMgmtModal);
  }
  const teamAccessHeaderBtn = document.getElementById('team-access-header-btn');
  if (teamAccessHeaderBtn) {
    teamAccessHeaderBtn.addEventListener('click', openUserMgmtModal);
  }
  if (userMgmtModalCloseBtn) {
    userMgmtModalCloseBtn.addEventListener('click', closeUserMgmtModal);
  }
  if (btnRefreshUsersList) {
    btnRefreshUsersList.addEventListener('click', fetchAndRenderUsers);
  }
  if (userMgmtModal) {
    userMgmtModal.addEventListener('click', (e) => {
      if (e.target === userMgmtModal) closeUserMgmtModal();
    });
  }

  // =========================================================================
  // Sales Person Performance & Activity Report Modal
  // =========================================================================
  const salesReportModal = document.getElementById('sales-report-modal');
  const salesReportHeaderBtn = document.getElementById('sales-report-header-btn');
  const salesReportMenuBtn = document.getElementById('sales-report-menu-btn');
  const salesReportModalCloseBtn = document.getElementById('sales-report-modal-close-btn');
  const reportSpSelect = document.getElementById('report-sp-select');
  const reportDatePreset = document.getElementById('report-date-preset');
  const reportCustomDateWrap = document.getElementById('report-custom-date-wrap');
  const reportDateFrom = document.getElementById('report-date-from');
  const reportDateTo = document.getElementById('report-date-to');
  const btnRefreshReport = document.getElementById('btn-refresh-report');
  const btnPrintReport = document.getElementById('btn-print-report');

  function openSalesReportModal() {
    if (toolsDropdownWrapper) toolsDropdownWrapper.classList.remove('open');
    if (salesReportModal) salesReportModal.style.display = 'flex';
    populateReportSpDropdown();
    fetchAndRenderSalesReport();
  }

  function closeSalesReportModal() {
    if (salesReportModal) salesReportModal.style.display = 'none';
  }

  function populateReportSpDropdown() {
    if (!reportSpSelect) return;
    const currentVal = reportSpSelect.value;
    const validSalesPersons = (state.salesPersons || []).filter(sp => isValidSalesPersonName(sp.name));
    const isAdmin = (state.user && state.user.role && state.user.role.toLowerCase() === 'admin');

    let opts = '';
    if (isAdmin) {
      opts += '<option value="all">All Sales Persons (Team Overview)</option>';
      validSalesPersons.forEach(sp => {
        opts += `<option value="${escapeHtml(sp.name)}">${escapeHtml(sp.name)}</option>`;
      });
      reportSpSelect.innerHTML = opts;
      reportSpSelect.disabled = false;
      if (currentVal) reportSpSelect.value = currentVal;
    } else {
      const myName = (state.user && state.user.sales_person_name) ? state.user.sales_person_name : '';
      reportSpSelect.innerHTML = `<option value="${escapeHtml(myName)}">${escapeHtml(myName)} (My Performance)</option>`;
      reportSpSelect.value = myName;
      reportSpSelect.disabled = true;
    }
  }

  async function fetchAndRenderSalesReport() {
    const spVal = reportSpSelect ? reportSpSelect.value : 'all';
    const datePresetVal = reportDatePreset ? reportDatePreset.value : 'all';
    let url = `/api/reports/sales-person?sales_person=${encodeURIComponent(spVal)}&date_preset=${encodeURIComponent(datePresetVal)}`;

    if (datePresetVal === 'custom') {
      const fromVal = reportDateFrom ? reportDateFrom.value : '';
      const toVal = reportDateTo ? reportDateTo.value : '';
      if (fromVal) url += `&start_date=${encodeURIComponent(fromVal)}`;
      if (toVal) url += `&end_date=${encodeURIComponent(toVal)}`;
    }

    try {
      const res = await apiFetch(url);
      if (!res.ok) throw new Error("Failed to load report");
      const data = await res.json();

      // Render KPI cards
      const s = data.summary || {};
      const repKpiAssigned = document.getElementById('rep-kpi-assigned');
      const repKpiCalls = document.getElementById('rep-kpi-calls');
      const repKpiCallsRate = document.getElementById('rep-kpi-calls-rate');
      const repKpiEnrolled = document.getElementById('rep-kpi-enrolled');
      const repKpiConvRate = document.getElementById('rep-kpi-conv-rate');
      const repKpiRevenue = document.getElementById('rep-kpi-revenue');
      const repKpiPendingRevenue = document.getElementById('rep-kpi-pending-revenue');
      const repKpiFollowup = document.getElementById('rep-kpi-followup');
      const repKpiDnp = document.getElementById('rep-kpi-dnp');

      if (repKpiAssigned) repKpiAssigned.textContent = (s.total_assigned || 0).toLocaleString();
      if (repKpiCalls) repKpiCalls.textContent = (s.calls_done || 0).toLocaleString();
      if (repKpiCallsRate) repKpiCallsRate.textContent = `${s.call_pct || 0}% call rate`;
      if (repKpiEnrolled) repKpiEnrolled.textContent = (s.enrolled || 0).toLocaleString();
      if (repKpiConvRate) repKpiConvRate.textContent = `${s.conversion_pct || 0}% conversion`;
      if (repKpiRevenue) repKpiRevenue.textContent = `₹${(s.total_revenue || 0).toLocaleString()}`;
      if (repKpiPendingRevenue) repKpiPendingRevenue.textContent = `₹${(s.pending_revenue || 0).toLocaleString()} pending`;

      const followUpStage = (data.stages || []).find(st => st.stage === 'Follow Up');
      const dnpStage = (data.stages || []).find(st => st.stage.includes('DNP'));
      if (repKpiFollowup) repKpiFollowup.textContent = followUpStage ? (followUpStage.count || 0) : 0;
      if (repKpiDnp) repKpiDnp.textContent = dnpStage ? (dnpStage.count || 0) : 0;

      // Render Stage Distribution Bars
      const stageBarsContainer = document.getElementById('rep-stage-bars-container');
      if (stageBarsContainer && data.stages) {
        let barsHtml = '';
        data.stages.forEach(st => {
          barsHtml += `
            <div class="stage-bar-item">
              <div class="stage-bar-header">
                <span style="color:${st.color}; font-size:0.8rem;">● ${escapeHtml(st.stage)}</span>
                <span style="color:#0f172a; font-weight:800;">${st.count} <span style="font-size:0.7rem; color:#64748b; font-weight:500;">(${st.pct}%)</span></span>
              </div>
              <div class="stage-bar-track">
                <div class="stage-bar-fill" style="width:${Math.min(100, Math.max(st.pct, st.count > 0 ? 4 : 0))}%; background:${st.color};"></div>
              </div>
            </div>
          `;
        });
        stageBarsContainer.innerHTML = barsHtml;
      }

      // Render Team Leaderboard Table
      const teamTbody = document.getElementById('rep-team-tbody');
      if (teamTbody && data.team_summary) {
        let teamHtml = '';
        data.team_summary.forEach((tm, idx) => {
          const rank = idx + 1;
          const rankClass = rank === 1 ? 'rank-1' : (rank === 2 ? 'rank-2' : (rank === 3 ? 'rank-3' : 'rank-other'));
          teamHtml += `
            <tr>
              <td>
                <span class="rank-badge ${rankClass}">#${rank}</span>
                <strong style="color:var(--text-main); font-size:0.85rem;">${escapeHtml(tm.sales_person)}</strong>
              </td>
              <td><strong>${tm.total_assigned}</strong></td>
              <td><span style="color:#0b2c5f; font-weight:700;">${tm.calls_done}</span></td>
              <td><span style="font-size:0.75rem; font-weight:700; color:#081e42;">${tm.call_pct}%</span></td>
              <td><span style="color:#16a34a; font-weight:800;">${tm.enrolled}</span></td>
              <td><span style="font-size:0.75rem; font-weight:700; color:#15803d;">${tm.conv_pct}%</span></td>
              <td><span style="color:#d97706; font-weight:600;">${tm.follow_up}</span></td>
              <td><span style="color:#dc2626; font-weight:600;">${tm.dnp}</span></td>
              <td><strong style="color:#0b2c5f;">₹${Number(tm.revenue || 0).toLocaleString()}</strong></td>
            </tr>
          `;
        });
        teamTbody.innerHTML = teamHtml;
      }

      // Render Recent Activity Logs
      const actTbody = document.getElementById('rep-activity-tbody');
      if (actTbody) {
        if (!data.recent_activity || !data.recent_activity.length) {
          actTbody.innerHTML = '<tr><td colspan="7" class="text-center" style="padding:1.25rem; color:#64748b;">No recent remarks or calls logged for this period.</td></tr>';
        } else {
          let actHtml = '';
          data.recent_activity.forEach(a => {
            const timeStr = a.edited_at ? a.edited_at.replace('T', ' ').slice(0, 16) : '-';
            const stageStr = a.new_stage || a.previous_stage || 'Follow Up';
            const amtStr = a.amount_paid > 0 ? `₹${Number(a.amount_paid).toLocaleString()}` : '-';
            actHtml += `
              <tr>
                <td style="font-size:0.75rem; color:#64748b;">${timeStr}</td>
                <td><strong>${escapeHtml(a.lead_name || 'Prospect')}</strong></td>
                <td style="font-family:monospace; font-size:0.8rem;">${escapeHtml(cleanPhone(a.phone_number))}</td>
                <td><span class="stage-tag ${stageStr.replace(/\s+/g, '-')}">${escapeHtml(stageStr)}</span></td>
                <td style="max-width:240px; overflow:hidden; text-overflow:ellipsis; white-space:nowrap;" title="${escapeHtml(a.notes || '')}">${escapeHtml(a.notes || '-')}</td>
                <td style="font-weight:700; color:#16a34a;">${amtStr}</td>
                <td style="font-size:0.775rem; color:#475569;">${escapeHtml(a.sales_person || a.edited_by || '-')}</td>
              </tr>
            `;
          });
          actTbody.innerHTML = actHtml;
        }
      }

    } catch (err) {
      console.error("Error loading sales report:", err);
      showToast('Error loading report: ' + err.message, 'error');
    }
  }

  if (salesReportHeaderBtn) {
    salesReportHeaderBtn.addEventListener('click', openSalesReportModal);
  }
  if (salesReportMenuBtn) {
    salesReportMenuBtn.addEventListener('click', openSalesReportModal);
  }
  if (salesReportModalCloseBtn) {
    salesReportModalCloseBtn.addEventListener('click', closeSalesReportModal);
  }
  if (btnRefreshReport) {
    btnRefreshReport.addEventListener('click', fetchAndRenderSalesReport);
  }
  if (reportSpSelect) {
    reportSpSelect.addEventListener('change', fetchAndRenderSalesReport);
  }
  if (reportDatePreset) {
    reportDatePreset.addEventListener('change', () => {
      if (reportCustomDateWrap) {
        reportCustomDateWrap.style.display = (reportDatePreset.value === 'custom') ? 'inline-flex' : 'none';
      }
      fetchAndRenderSalesReport();
    });
  }
  if (reportDateFrom) reportDateFrom.addEventListener('change', fetchAndRenderSalesReport);
  if (reportDateTo) reportDateTo.addEventListener('change', fetchAndRenderSalesReport);
  if (btnPrintReport) {
    btnPrintReport.addEventListener('click', () => {
      window.print();
    });
  }
  if (salesReportModal) {
    salesReportModal.addEventListener('click', (e) => {
      if (e.target === salesReportModal) closeSalesReportModal();
    });
  }

  // ==========================================================================
  // Manual Add Lead Modal Handlers (1 by 1 Entry)
  // ==========================================================================
  function openAddLeadModal() {
    if (toolsDropdownWrapper) toolsDropdownWrapper.classList.remove('open');
    if (addLeadModal) {
      populateSalesPersonDropdowns();
      populateCenterDropdown();

      if (addLeadForm) addLeadForm.reset();
      if (newLeadAssigned) newLeadAssigned.value = 'Unassigned';
      if (newLeadStage) newLeadStage.value = 'New Lead';
      if (newLeadAmount) newLeadAmount.value = '';
      if (newLeadCategory) newLeadCategory.value = 'Academy Leads (Meta Ad)';
      if (newLeadCenter) newLeadCenter.value = '';
      if (newLeadScheduledTime) newLeadScheduledTime.value = '';

      if (addLeadSubmitBtn) addLeadSubmitBtn.disabled = false;
      if (addLeadSubmitText) addLeadSubmitText.textContent = 'Save Lead';
      if (addLeadSpinner) addLeadSpinner.style.display = 'none';

      addLeadModal.style.display = 'flex';
      setTimeout(() => {
        if (newLeadName) newLeadName.focus();
      }, 50);
    }
  }

  function closeAddLeadModal() {
    if (addLeadModal) addLeadModal.style.display = 'none';
  }

  if (addLeadBtn) {
    addLeadBtn.addEventListener('click', openAddLeadModal);
  }

  if (addLeadMenuBtn) {
    addLeadMenuBtn.addEventListener('click', openAddLeadModal);
  }

  if (addLeadModalCloseBtn) {
    addLeadModalCloseBtn.addEventListener('click', closeAddLeadModal);
  }

  if (addLeadCancelBtn) {
    addLeadCancelBtn.addEventListener('click', closeAddLeadModal);
  }

  if (addLeadModal) {
    addLeadModal.addEventListener('click', (e) => {
      if (e.target === addLeadModal) closeAddLeadModal();
    });
  }

  if (newLeadStage) {
    newLeadStage.addEventListener('change', () => {
      const val = newLeadStage.value;
      const schedGroup = document.getElementById('new-lead-sched-group');
      const schedLabel = schedGroup ? schedGroup.querySelector('label') : null;
      if (val === 'Visit Schedule') {
        if (schedLabel) schedLabel.innerHTML = 'Demo Session Date & Time <span class="required">*</span>';
        if (newLeadScheduledTime && !newLeadScheduledTime.value) {
          const tomorrow10 = new Date();
          tomorrow10.setDate(tomorrow10.getDate() + 1);
          tomorrow10.setHours(10, 0, 0, 0);
          newLeadScheduledTime.value = toLocalISOString(tomorrow10);
        }
      } else if (val === 'Follow Up') {
        if (schedLabel) schedLabel.textContent = 'Follow-Up Callback Date & Time';
      } else if (val === 'Callback required') {
        if (schedLabel) schedLabel.textContent = 'Callback Date & Time (Optional)';
      } else if (val === 'DNP') {
        if (schedLabel) schedLabel.textContent = 'DNP Callback Date & Time';
      } else {
        if (schedLabel) schedLabel.textContent = 'Scheduled Date & Time (Optional)';
      }

      const amtGroup = document.getElementById('new-lead-amount-group');
      const amtLabel = amtGroup ? amtGroup.querySelector('label') : null;
      if (amtLabel) {
        if (val === 'Enrolled') {
          amtLabel.innerHTML = 'Amount Paid (INR ₹) <span class="required">*</span>';
        } else {
          amtLabel.innerHTML = 'Amount (INR ₹)';
        }
      }
    });
  }

  if (addLeadForm) {
    addLeadForm.addEventListener('submit', async (e) => {
      e.preventDefault();

      const name = (newLeadName ? newLeadName.value : '').trim();
      const phone = (newLeadPhone ? newLeadPhone.value : '').trim();

      if (!name) {
        showToast('Name is mandatory', 'error');
        if (newLeadName) newLeadName.focus();
        return;
      }

      if (!phone) {
        showToast('Contact Number is mandatory', 'error');
        if (newLeadPhone) newLeadPhone.focus();
        return;
      }

      const rawAmt = newLeadAmount ? parseFloat(newLeadAmount.value) : 0;
      const amount = isNaN(rawAmt) ? 0 : rawAmt;
      const category = (newLeadCategory ? newLeadCategory.value : '').trim() || 'Academy Leads (Meta Ad)';

      const payload = {
        name: name,
        number: phone,
        City: (newLeadCity ? newLeadCity.value : '').trim(),
        email: (newLeadEmail ? newLeadEmail.value : '').trim(),
        program: (newLeadProgram ? newLeadProgram.value : '').trim(),
        Package: (newLeadPackage ? newLeadPackage.value : '').trim(),
        assigned_to: (newLeadAssigned ? newLeadAssigned.value : 'Unassigned').trim(),
        Center: (newLeadCenter ? newLeadCenter.value : '').trim(),
        lead_stage: (newLeadStage ? newLeadStage.value : 'New Lead').trim(),
        category: category,
        lead_source: category,
        amount: amount,
        amount_paid: amount,
        scheduled_time: (newLeadScheduledTime ? newLeadScheduledTime.value : '').trim(),
        Remarks: (newLeadRemarks ? newLeadRemarks.value : '').trim()
      };

      if (addLeadSubmitBtn) addLeadSubmitBtn.disabled = true;
      if (addLeadSubmitText) addLeadSubmitText.textContent = 'Saving...';
      if (addLeadSpinner) addLeadSpinner.style.display = 'inline-block';

      try {
        const res = await apiFetch('/api/leads', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(payload)
        });

        const data = await res.json();
        if (res.ok && data.success) {
          showToast(data.message || `Lead for "${name}" added successfully!`, 'success');
          closeAddLeadModal();
          // Reload leads & refresh stats
          fetchLeads();
          fetchStats();
          fetchSalesPersons();
        } else {
          showToast(data.error || 'Failed to save lead. Please check details.', 'error');
        }
      } catch (err) {
        console.error('Error adding lead:', err);
        showToast('Network error while saving lead. Please try again.', 'error');
      } finally {
        if (addLeadSubmitBtn) addLeadSubmitBtn.disabled = false;
        if (addLeadSubmitText) addLeadSubmitText.textContent = 'Save Lead';
        if (addLeadSpinner) addLeadSpinner.style.display = 'none';
      }
    });
  }

  // ==========================================================================
  // Import Sheet Pop up Modal Handlers
  // ==========================================================================
  let currentSelectedCsvFile = null;

  function openImportModal() {
    if (toolsDropdownWrapper) toolsDropdownWrapper.classList.remove('open');
    if (importModal) importModal.style.display = 'flex';
    // Reset file input & selection display
    currentSelectedCsvFile = null;
    if (csvFileInput) csvFileInput.value = '';
    if (fileSelectionContainer) fileSelectionContainer.style.display = 'none';
    if (confirmImportBtn) confirmImportBtn.disabled = false;
    if (confirmImportText) confirmImportText.textContent = 'Import Leads Now';
    switchImportTab('csv');
  }

  function closeImportModal() {
    if (importModal) importModal.style.display = 'none';
    currentSelectedCsvFile = null;
    if (csvFileInput) csvFileInput.value = '';
    if (fileSelectionContainer) fileSelectionContainer.style.display = 'none';
  }

  if (importSheetBtn) {
    importSheetBtn.addEventListener('click', openImportModal);
  }

  if (importSheetMenuBtn) {
    importSheetMenuBtn.addEventListener('click', openImportModal);
  }

  if (importModalCloseBtn) {
    importModalCloseBtn.addEventListener('click', closeImportModal);
  }

  if (importModal) {
    importModal.addEventListener('click', (e) => {
      if (e.target === importModal) closeImportModal();
    });
  }

  // Category Picker logic in Import Modal
  const selectedImportCategoryInput = document.getElementById('selected-import-category');
  const selectedCatDisplay = document.getElementById('selected-cat-display');
  const catChoiceButtons = document.querySelectorAll('.btn-cat-choice');

  function setImportCategory(catName) {
    if (selectedImportCategoryInput) selectedImportCategoryInput.value = catName;
    catChoiceButtons.forEach(btn => {
      btn.classList.toggle('active', btn.getAttribute('data-category') === catName);
    });
    if (selectedCatDisplay) {
      let icon = '📋';
      if (catName === 'Pending Payment') icon = '💳';
      else if (catName === 'Academy Leads (Meta Ad)' || catName === 'Academy Leads') icon = '🎯';
      else if (catName === 'Center Traffic') icon = '🏬';
      else if (catName === 'Home Training') icon = '🏠';
      selectedCatDisplay.textContent = `Uploading as: ${icon} ${catName}`;
    }
    const catParam = (catName && catName !== 'auto') ? `?category=${encodeURIComponent(catName)}` : '';
    const gridLink = document.getElementById('tab-choose-sheet-grid');
    if (gridLink) gridLink.href = `/grid-import${catParam}`;
    const gridBannerLink = document.getElementById('btn-grid-banner-open');
    if (gridBannerLink) gridBannerLink.href = `/grid-import${catParam}`;
  }

  catChoiceButtons.forEach(btn => {
    btn.addEventListener('click', () => {
      const cat = btn.getAttribute('data-category');
      if (cat) setImportCategory(cat);
    });
  });

  // Clicking download sample button also auto-selects the category in Step 2
  document.querySelectorAll('.sample-sub-btn, .btn-sample-file').forEach(btn => {
    btn.addEventListener('click', () => {
      const href = btn.getAttribute('href') || '';
      if (href.includes('pending_payments')) setImportCategory('Pending Payment');
      else if (href.includes('academy_leads')) setImportCategory('Academy Leads (Meta Ad)');
      else if (href.includes('center_traffic')) setImportCategory('Center Traffic');
      else if (href.includes('home_training')) setImportCategory('Home Training');
    });
  });

  // Trigger file chooser
  if (uploadCsvTriggerBtn && csvFileInput) {
    uploadCsvTriggerBtn.addEventListener('click', () => {
      csvFileInput.click();
    });
  }

  if (csvFileInput) {
    csvFileInput.addEventListener('change', (e) => {
      const file = e.target.files && e.target.files[0];
      if (!file) return;

      // Validate format: must be .csv
      if (!file.name.toLowerCase().endsWith('.csv')) {
        showToast('Please select a CSV file (.csv format only). If using Excel, save as CSV first.', 'error');
        csvFileInput.value = '';
        currentSelectedCsvFile = null;
        if (fileSelectionContainer) fileSelectionContainer.style.display = 'none';
        return;
      }

      currentSelectedCsvFile = file;
      if (selectedFileName) selectedFileName.textContent = file.name;
      if (selectedFileSize) {
        const sizeKb = (file.size / 1024).toFixed(1);
        selectedFileSize.textContent = `${sizeKb} KB`;
      }
      let curCat = selectedImportCategoryInput ? selectedImportCategoryInput.value : 'auto';
      if (curCat === 'auto' || !curCat) {
        const fn = file.name.toLowerCase();
        if (fn.includes('academy') || fn.includes('meta')) {
          curCat = 'Academy Leads (Meta Ad)';
        } else if (fn.includes('traffic') || fn.includes('center_view') || fn.includes('visitor')) {
          curCat = 'Center Traffic';
        } else if (fn.includes('pending') || fn.includes('payment')) {
          curCat = 'Pending Payment';
        } else if (fn.includes('home')) {
          curCat = 'Home Training';
        }
      }
      setImportCategory(curCat);
      if (fileSelectionContainer) {
        fileSelectionContainer.style.display = 'flex';
      }
    });
  }

  if (confirmImportBtn) {
    confirmImportBtn.addEventListener('click', async () => {
      if (!currentSelectedCsvFile) {
        showToast('Please choose a CSV file first', 'error');
        return;
      }

      confirmImportBtn.disabled = true;
      if (confirmImportText) {
        confirmImportText.innerHTML = '<span class="btn-spinner"></span> Importing & Syncing...';
      }

      // Show inline progress bar in import modal
      if (importModalProgressContainer) {
        importModalProgressContainer.style.display = 'block';
        if (importModalProgressBar) importModalProgressBar.style.width = '15%';
        if (importModalProgressPct) importModalProgressPct.textContent = '15%';
        if (importModalProgressLabel) importModalProgressLabel.textContent = 'Parsing and uploading CSV file...';
        if (importModalProgressDetail) importModalProgressDetail.textContent = 'Validating columns and preparing database...';
      }

      // Simulated smooth progress while network request runs
      let simulatedPct = 15;
      const progressTimer = setInterval(() => {
        if (simulatedPct < 85) {
          simulatedPct += Math.floor(Math.random() * 8) + 4;
          if (simulatedPct > 85) simulatedPct = 85;
          if (importModalProgressBar) importModalProgressBar.style.width = `${simulatedPct}%`;
          if (importModalProgressPct) importModalProgressPct.textContent = `${simulatedPct}%`;
          if (importModalProgressLabel) {
            importModalProgressLabel.textContent = `Processing records safely (${simulatedPct}%)...`;
          }
        }
      }, 350);

      const selectedCat = selectedImportCategoryInput ? selectedImportCategoryInput.value : 'auto';
      const formData = new FormData();
      formData.append('file', currentSelectedCsvFile);
      formData.append('lead_source', selectedCat);

      try {
        const res = await apiFetch('/api/import-csv', {
          method: 'POST',
          body: formData
        });
        clearInterval(progressTimer);
        const result = await res.json();

        if (result.success) {
          if (importModalProgressBar) importModalProgressBar.style.width = '100%';
          if (importModalProgressPct) importModalProgressPct.textContent = '100%';
          if (importModalProgressLabel) importModalProgressLabel.textContent = 'Import Complete!';
          if (importModalProgressDetail) {
            importModalProgressDetail.textContent = `Processed ${result.total_rows || result.count} rows: ${result.count} leads added/updated (${result.skipped || 0} blank rows safely skipped).`;
          }

          showToast(result.message || 'Leads imported into Main Sheet successfully!', 'success');
          displayImportResultSummary(result);
          confirmImportBtn.disabled = false;
          if (confirmImportText) confirmImportText.textContent = 'Import Leads Now';

        } else {
          clearInterval(progressTimer);
          showToast(result.error || 'Failed to import CSV leads', 'error');
          confirmImportBtn.disabled = false;
          if (confirmImportText) confirmImportText.textContent = 'Retry Import';
          if (importModalProgressContainer) importModalProgressContainer.style.display = 'none';
        }
      } catch (err) {
        clearInterval(progressTimer);
        showToast('Network error during CSV import: ' + err.message, 'error');
        confirmImportBtn.disabled = false;
        if (confirmImportText) confirmImportText.textContent = 'Retry Import';
        if (importModalProgressContainer) importModalProgressContainer.style.display = 'none';
      }
    });
  }

    // ==========================================================================
  // Interactive Excel Spreadsheet Grid Logic & Undo Feature
  // ==========================================================================
  const tabChooseCsv = document.getElementById('tab-choose-csv');
  const tabChooseSheetGrid = document.getElementById('tab-choose-sheet-grid');
  const tabChooseGsheet = document.getElementById('tab-choose-gsheet');
  const csvUploadSection = document.getElementById('csv-upload-section');
  const sheetGridSection = document.getElementById('sheet-grid-section');
  const gsheetLinkSection = document.getElementById('gsheet-link-section');
  const importGsheetUrl = document.getElementById('import-gsheet-url');
  const confirmGsheetImportBtn = document.getElementById('confirm-gsheet-import-btn');

  // Sheet Grid Elements
  const gridTemplatePill = document.getElementById('grid-template-pill');
  const gridRowCounterBadge = document.getElementById('grid-row-counter-badge');
  const btnGridCopyHeaders = document.getElementById('btn-grid-copy-headers');
  const btnGridClear = document.getElementById('btn-grid-clear');
  const btnToggleQuickPaste = document.getElementById('btn-toggle-quick-paste');
  const gridTextPasteBox = document.getElementById('grid-text-paste-box');
  const gridRawTextInput = document.getElementById('grid-raw-text-input');
  const btnGridParseText = document.getElementById('btn-grid-parse-text');
  const excelGridWrapper = document.getElementById('excel-grid-wrapper');
  const excelGridThead = document.getElementById('excel-grid-thead');
  const excelGridTbody = document.getElementById('excel-grid-tbody');
  const btnGridImportSubmit = document.getElementById('btn-grid-import-submit');
  const btnGridImportText = document.getElementById('btn-grid-import-text');

  // Exact column definitions matching TIDA categories & sample templates
  const GRID_CONFIG = {
    'Home Training': {
      icon: '🏠',
      columns: [
        { label: 'Full Name', required: true, width: '150px' },
        { label: 'Phone Number', required: true, width: '130px' },
        { label: 'City', required: false, width: '110px' },
        { label: 'Email', required: false, width: '150px' },
        { label: 'Training Program Interested In', required: false, width: '170px' },
        { label: 'Preferred Time Slot', required: false, width: '135px' },
        { label: 'Lead Stage', required: false, width: '120px' },
        { label: 'Remarks', required: false, width: '170px' },
        { label: 'Sales Person', required: false, width: '130px' }
      ]
    },
    'Academy Leads (Meta Ad)': {
      icon: '🎯',
      columns: [
        { label: 'Date', required: false, width: '120px' },
        { label: 'Customer Name', required: true, width: '150px' },
        { label: 'Contact Number', required: true, width: '130px' },
        { label: 'City', required: false, width: '120px' },
        { label: 'Center', required: false, width: '130px' },
        { label: 'Sport', required: false, width: '120px' },
        { label: 'Preferred Slot', required: false, width: '120px' },
        { label: 'Sales Person', required: false, width: '130px' },
        { label: 'Remarks', required: false, width: '170px' }
      ]
    },
    'Pending Payment': {
      icon: '💳',
      columns: [
        { label: 'Date of Enrollment', required: false, width: '135px' },
        { label: 'Name of Customer', required: true, width: '150px' },
        { label: 'Contact number', required: true, width: '130px' },
        { label: 'City', required: false, width: '120px' },
        { label: 'Package', required: false, width: '140px' },
        { label: 'Amount', required: false, width: '120px' },
        { label: 'Center', required: false, width: '130px' },
        { label: 'Sport', required: false, width: '120px' },
        { label: 'Sales Person', required: false, width: '130px' },
        { label: 'Remarks', required: false, width: '170px' }
      ]
    },
    'Center Traffic': {
      icon: '🏬',
      columns: [
        { label: 'Date', required: false, width: '120px' },
        { label: 'Name of Customer', required: true, width: '150px' },
        { label: 'Contact number', required: true, width: '130px' },
        { label: 'City', required: false, width: '120px' },
        { label: 'Center', required: true, width: '140px' },
        { label: 'Sport', required: false, width: '120px' },
        { label: 'Sales Person', required: false, width: '130px' },
        { label: 'Remarks', required: false, width: '170px' }
      ]
    }
  };

  let currentGridData = [];
  let currentGridCategory = 'Home Training';
  let activeSelectedCell = null;
  let gridUndoStack = [];
  let gridRedoStack = [];

  function pushGridState() {
    gridUndoStack.push(JSON.stringify(currentGridData));
    if (gridUndoStack.length > 50) gridUndoStack.shift();
    gridRedoStack = [];
    updateUndoRedoButtons();
  }

  function updateUndoRedoButtons() {
    const btnUndo = document.getElementById('btn-modal-undo');
    const btnRedo = document.getElementById('btn-modal-redo');
    if (btnUndo) btnUndo.disabled = gridUndoStack.length === 0;
    if (btnRedo) btnRedo.disabled = gridRedoStack.length === 0;
  }

  function performGridUndo() {
    if (gridUndoStack.length === 0) return;
    gridRedoStack.push(JSON.stringify(currentGridData));
    currentGridData = JSON.parse(gridUndoStack.pop());
    renderGridTbodyOnly();
    updateGridRowCount();
    updateUndoRedoButtons();
    showToast('Undo performed', 'info');
  }

  function performGridRedo() {
    if (gridRedoStack.length === 0) return;
    gridUndoStack.push(JSON.stringify(currentGridData));
    currentGridData = JSON.parse(gridRedoStack.pop());
    renderGridTbodyOnly();
    updateGridRowCount();
    updateUndoRedoButtons();
    showToast('Redo performed', 'info');
  }

  const btnModalUndo = document.getElementById('btn-modal-undo');
  if (btnModalUndo) btnModalUndo.addEventListener('click', performGridUndo);
  const btnModalRedo = document.getElementById('btn-modal-redo');
  if (btnModalRedo) btnModalRedo.addEventListener('click', performGridRedo);

  // Tab Switching between CSV and Google Sheet in popup
  function switchImportTab(activeTab) {
    if (tabChooseCsv) tabChooseCsv.className = activeTab === 'csv' ? 'btn btn-sm btn-primary' : 'btn btn-sm btn-outline';
    if (tabChooseGsheet) tabChooseGsheet.className = activeTab === 'gsheet' ? 'btn btn-sm btn-primary' : 'btn btn-sm btn-outline';

    if (csvUploadSection) csvUploadSection.style.display = activeTab === 'csv' ? 'block' : 'none';
    if (gsheetLinkSection) gsheetLinkSection.style.display = activeTab === 'gsheet' ? 'block' : 'none';
  }

  if (tabChooseCsv) {
    tabChooseCsv.addEventListener('click', () => switchImportTab('csv'));
  }
  if (tabChooseGsheet) {
    tabChooseGsheet.addEventListener('click', () => switchImportTab('gsheet'));
  }
  if (tabChooseSheetGrid) {
    tabChooseSheetGrid.addEventListener('click', (e) => {
      e.preventDefault();
      const curCat = selectedImportCategoryInput ? selectedImportCategoryInput.value : 'Home Training';
      const catParam = (curCat && curCat !== 'auto') ? '?category=' + encodeURIComponent(curCat) : '';
      window.open('/grid-import' + catParam, '_blank');
    });
  }

  function renderExcelGrid(cat, preserveIfSame = true) {
    const normCat = GRID_CONFIG[cat] ? cat : 'Home Training';
    const config = GRID_CONFIG[normCat];
    currentGridCategory = normCat;

    if (gridTemplatePill) {
      gridTemplatePill.innerHTML = `${config.icon} ${normCat} Columns (${config.columns.length})`;
    }

    if (!preserveIfSame || currentGridData.length === 0) {
      const initialRowCount = 6;
      currentGridData = [];
      for (let r = 0; r < initialRowCount; r++) {
        currentGridData.push(new Array(config.columns.length).fill(''));
      }
      gridUndoStack = [];
      gridRedoStack = [];
      updateUndoRedoButtons();
    } else {
      const targetCols = config.columns.length;
      currentGridData = currentGridData.map(row => {
        const newRow = [...row];
        while (newRow.length < targetCols) newRow.push('');
        return newRow.slice(0, targetCols);
      });
    }

    renderGridThead(config.columns);
    renderGridTbody(config.columns);
    updateGridRowCount();
    hideGridFillHandle();
  }

  function getColLetter(index) {
    let result = '';
    let num = index + 1;
    while (num > 0) {
      let rem = (num - 1) % 26;
      result = String.fromCharCode(65 + rem) + result;
      num = Math.floor((num - 1) / 26);
    }
    return result;
  }

  function renderGridThead(columns) {
    if (!excelGridThead) return;
    let html = '<tr>';
    html += '<th class="grid-corner-cell">#</th>';
    columns.forEach((col, idx) => {
      const reqMarker = col.required ? '<span style="color:#ef4444; font-weight:800; margin-left:2px;">*</span>' : '';
      const colLetter = getColLetter(idx);
      html += `
        <th style="min-width: ${col.width || '120px'};">
          <div class="th-col-letter">${colLetter}</div>
          <div class="th-col-title">${escapeHtml(col.label)}${reqMarker}</div>
        </th>
      `;
    });
    html += '</tr>';
    excelGridThead.innerHTML = html;
  }

  function renderGridTbody(columns) {
    if (!excelGridTbody) return;
    let html = '';
    currentGridData.forEach((row, rIdx) => {
      html += `<tr>`;
      html += `<td class="grid-row-header">${rIdx + 1}</td>`;
      columns.forEach((col, cIdx) => {
        const val = row[cIdx] || '';
        const ph = col.required ? 'Required *' : '';
        html += `
          <td data-row="${rIdx}" data-col="${cIdx}">
            <input type="text"
                   class="grid-cell-input"
                   data-row="${rIdx}"
                   data-col="${cIdx}"
                   value="${escapeHtml(val)}"
                   placeholder="${escapeHtml(ph)}"
                   autocomplete="off"
                   spellcheck="false">
          </td>
        `;
      });
      html += `</tr>`;
    });
    excelGridTbody.innerHTML = html;
  }

  function renderGridTbodyOnly() {
    const config = GRID_CONFIG[currentGridCategory] || GRID_CONFIG['Home Training'];
    renderGridTbody(config.columns);
  }

  const fillHandle = document.getElementById('modal-grid-fill-handle');

  function positionFillHandle(inputEl) {
    if (!fillHandle || !inputEl) return;
    const td = inputEl.closest('td');
    if (!td || !excelGridWrapper) return;

    activeSelectedCell = inputEl;
    const tdRect = td.getBoundingClientRect();
    const wrapperRect = excelGridWrapper.getBoundingClientRect();

    fillHandle.style.display = 'block';
    fillHandle.style.left = (tdRect.right - wrapperRect.left + excelGridWrapper.scrollLeft - 5) + 'px';
    fillHandle.style.top = (tdRect.bottom - wrapperRect.top + excelGridWrapper.scrollTop - 5) + 'px';
  }

  function hideGridFillHandle() {
    if (fillHandle) fillHandle.style.display = 'none';
    activeSelectedCell = null;
  }

  function fillDownSelectedCell() {
    if (!activeSelectedCell) {
      showToast('Click a cell first before filling down', 'warning');
      return;
    }
    const rIdx = parseInt(activeSelectedCell.getAttribute('data-row'), 10);
    const cIdx = parseInt(activeSelectedCell.getAttribute('data-col'), 10);
    const val = activeSelectedCell.value;

    if (!val) {
      showToast('Selected cell is empty', 'warning');
      return;
    }

    pushGridState();
    let filled = 0;
    for (let r = rIdx + 1; r < currentGridData.length; r++) {
      currentGridData[r][cIdx] = val;
      filled++;
    }

    renderGridTbodyOnly();
    updateGridRowCount();
    showToast(`Filled down across ${filled} rows!`, 'success');
  }

  const btnModalFillDown = document.getElementById('btn-modal-fill-down');
  if (btnModalFillDown) {
    btnModalFillDown.addEventListener('click', fillDownSelectedCell);
  }

  // Add Rows Logic
  const inputModalAddCount = document.getElementById('input-modal-add-count');
  const btnModalAddRowsSubmit = document.getElementById('btn-modal-add-rows-submit');
  const lblModalTotalRows = document.getElementById('lbl-modal-total-rows');
  const quickAddButtons = document.querySelectorAll('.btn-modal-quick-add');

  function addRowsToGrid(count) {
    const toAdd = parseInt(count, 10);
    if (isNaN(toAdd) || toAdd <= 0) return;
    pushGridState();

    const config = GRID_CONFIG[currentGridCategory] || GRID_CONFIG['Home Training'];
    const numCols = config.columns.length;

    for (let i = 0; i < toAdd; i++) {
      currentGridData.push(new Array(numCols).fill(''));
    }

    renderGridTbodyOnly();
    updateGridRowCount();
    showToast(`Added +${toAdd} rows to spreadsheet!`, 'success');
  }

  if (btnModalAddRowsSubmit && inputModalAddCount) {
    btnModalAddRowsSubmit.addEventListener('click', () => {
      addRowsToGrid(inputModalAddCount.value || 100);
    });
  }

  quickAddButtons.forEach(btn => {
    btn.addEventListener('click', () => {
      const cnt = btn.getAttribute('data-count');
      addRowsToGrid(cnt);
    });
  });

  // Table Delegation (Cell change, Paste, Navigation)
  if (excelGridTbody) {
    excelGridTbody.addEventListener('input', (e) => {
      if (!e.target.classList.contains('grid-cell-input')) return;
      const r = parseInt(e.target.getAttribute('data-row'), 10);
      const c = parseInt(e.target.getAttribute('data-col'), 10);
      if (currentGridData[r]) {
        currentGridData[r][c] = e.target.value;
      }
      updateGridRowCount();
    });

    excelGridTbody.addEventListener('focusin', (e) => {
      if (!e.target.classList.contains('grid-cell-input')) return;
      positionFillHandle(e.target);
    });

    // Native Paste Handler directly inside cells (handles multi-cell paste from Excel / Google Sheets)
    excelGridTbody.addEventListener('paste', (e) => {
      if (!e.target.classList.contains('grid-cell-input')) return;
      const clipboardText = (e.clipboardData || window.clipboardData).getData('text');
      if (!clipboardText) return;

      if (clipboardText.includes('\t') || clipboardText.includes('\n')) {
        e.preventDefault();
        const startRow = parseInt(e.target.getAttribute('data-row'), 10);
        const startCol = parseInt(e.target.getAttribute('data-col'), 10);
        applyPastedMatrix(clipboardText, startRow, startCol);
      }
    });
  }

  function applyPastedMatrix(rawText, startRow = 0, startCol = 0) {
    const lines = rawText.split(/\r?\n/).filter(line => line.length > 0);
    if (lines.length === 0) return;

    pushGridState();

    const config = GRID_CONFIG[currentGridCategory] || GRID_CONFIG['Home Training'];
    const maxCols = config.columns.length;

    let rowsNeeded = startRow + lines.length;
    while (currentGridData.length < rowsNeeded) {
      currentGridData.push(new Array(maxCols).fill(''));
    }

    let cellsUpdated = 0;
    lines.forEach((line, rOffset) => {
      const rIdx = startRow + rOffset;
      const tokens = line.split('\t');
      tokens.forEach((val, cOffset) => {
        const cIdx = startCol + cOffset;
        if (cIdx < maxCols) {
          currentGridData[rIdx][cIdx] = val.trim();
          cellsUpdated++;
        }
      });
    });

    renderGridTbodyOnly();
    updateGridRowCount();
    showToast(`Pasted ${lines.length} rows (${cellsUpdated} cells) successfully!`, 'success');
  }

  // Quick Paste Text Area Toggle
  if (btnToggleQuickPaste && gridTextPasteBox) {
    btnToggleQuickPaste.addEventListener('click', () => {
      const isHidden = gridTextPasteBox.style.display === 'none';
      gridTextPasteBox.style.display = isHidden ? 'block' : 'none';
      btnToggleQuickPaste.textContent = isHidden ? 'Hide Paste Box' : 'Text Paste Box';
    });
  }

  if (btnGridParseText && gridRawTextInput) {
    btnGridParseText.addEventListener('click', () => {
      const raw = gridRawTextInput.value;
      if (!raw.trim()) {
        showToast('Paste box is empty. Paste data from Excel or Google Sheets first.', 'warning');
        return;
      }
      applyPastedMatrix(raw, 0, 0);
      gridRawTextInput.value = '';
      if (gridTextPasteBox) gridTextPasteBox.style.display = 'none';
      if (btnToggleQuickPaste) btnToggleQuickPaste.textContent = 'Text Paste Box';
    });
  }

  // Copy Headers to Clipboard
  if (btnGridCopyHeaders) {
    btnGridCopyHeaders.addEventListener('click', () => {
      const config = GRID_CONFIG[currentGridCategory] || GRID_CONFIG['Home Training'];
      const headers = config.columns.map(c => c.label).join('\t');
      navigator.clipboard.writeText(headers).then(() => {
        showToast('Headers copied to clipboard! Paste directly into row 1 of Excel.', 'success');
      }).catch(() => {
        showToast('Could not copy headers automatically', 'error');
      });
    });
  }

  // Clear Grid
  if (btnGridClear) {
    btnGridClear.addEventListener('click', () => {
      if (!confirm('Are you sure you want to clear all spreadsheet rows?')) return;
      pushGridState();
      const config = GRID_CONFIG[currentGridCategory] || GRID_CONFIG['Home Training'];
      currentGridData = [];
      for (let i = 0; i < 6; i++) {
        currentGridData.push(new Array(config.columns.length).fill(''));
      }
      renderGridTbodyOnly();
      updateGridRowCount();
      hideGridFillHandle();
      showToast('Grid cleared', 'info');
    });
  }

  function updateGridRowCount() {
    const validRows = getValidGridRows();
    const count = validRows.length;
    if (gridRowCounterBadge) {
      gridRowCounterBadge.textContent = `${count} rows ready`;
    }
    if (btnGridImportText) {
      btnGridImportText.textContent = `Import to CRM (${count} Rows)`;
    }
    if (btnGridImportSubmit) {
      btnGridImportSubmit.disabled = (count === 0);
      btnGridImportSubmit.style.opacity = count === 0 ? '0.6' : '1';
    }
    if (lblModalTotalRows) {
      lblModalTotalRows.textContent = currentGridData.length;
    }
  }

  function getValidGridRows() {
    const config = GRID_CONFIG[currentGridCategory] || GRID_CONFIG['Home Training'];
    const valid = [];
    currentGridData.forEach(row => {
      if (!row || !row.some(c => c && c.trim())) return;
      valid.push(row);
    });
    return valid;
  }

  // Submit Grid Leads to Backend API
  if (btnGridImportSubmit) {
    btnGridImportSubmit.addEventListener('click', async () => {
      const config = GRID_CONFIG[currentGridCategory] || GRID_CONFIG['Home Training'];
      const validRows = getValidGridRows();

      if (validRows.length === 0) {
        showToast('Spreadsheet has no lead data to import. Please enter at least 1 lead row.', 'warning');
        return;
      }

      btnGridImportSubmit.disabled = true;
      if (btnGridImportText) btnGridImportText.textContent = `Importing ${validRows.length} Leads...`;
      if (importModalProgressContainer) {
        importModalProgressContainer.style.display = 'block';
        if (importModalProgressBar) importModalProgressBar.style.width = '20%';
        if (importModalProgressPct) importModalProgressPct.textContent = '20%';
        if (importModalProgressLabel) importModalProgressLabel.textContent = `Pushing ${validRows.length} leads to CRM...`;
        if (importModalProgressDetail) importModalProgressDetail.textContent = 'Processing and deduplicating rows...';
      }

      try {
        const normCat = currentGridCategory;
        const headers = config.columns.map(c => c.label);
        const payload = {
          category: normCat,
          headers: headers,
          rows: validRows
        };

        const res = await apiFetch('/api/import-grid', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(payload)
        });
        const result = await res.json();

        if (result.success) {
          if (importModalProgressBar) importModalProgressBar.style.width = '100%';
          if (importModalProgressPct) importModalProgressPct.textContent = '100%';
          if (importModalProgressLabel) importModalProgressLabel.textContent = 'Import Complete!';
          if (importModalProgressDetail) {
            importModalProgressDetail.textContent = `Imported ${result.count} leads (${result.new_count || 0} New, ${result.called_count || 0} Called).`;
          }

          showToast(result.message || 'Leads imported successfully from Sheet Grid!', 'success');
          displayImportResultSummary(result);
          renderExcelGrid(normCat, false);
        } else {
          showToast(result.error || 'Failed to import grid leads', 'error');
          if (importModalProgressContainer) importModalProgressContainer.style.display = 'none';
        }
      } catch (err) {
        showToast('Network error during grid import: ' + err.message, 'error');
        if (importModalProgressContainer) importModalProgressContainer.style.display = 'none';
      } finally {
        btnGridImportSubmit.disabled = false;
        updateGridRowCount();
      }
    });
  }

  // Google Sheet Link Import Execution
  if (confirmGsheetImportBtn) {
    confirmGsheetImportBtn.addEventListener('click', async () => {
      const url = importGsheetUrl ? importGsheetUrl.value.trim() : '';
      if (!url) {
        showToast('Please paste a valid Google Sheet link', 'error');
        return;
      }
      const selectedCat = selectedImportCategoryInput ? selectedImportCategoryInput.value : 'auto';

      confirmGsheetImportBtn.disabled = true;
      confirmGsheetImportBtn.innerHTML = `<span>Connecting & Importing...</span>`;
      if (importModalProgressContainer) {
        importModalProgressContainer.style.display = 'block';
        if (importModalProgressBar) importModalProgressBar.style.width = '35%';
        if (importModalProgressPct) importModalProgressPct.textContent = '35%';
        if (importModalProgressLabel) importModalProgressLabel.textContent = 'Downloading Google Sheet...';
        if (importModalProgressDetail) importModalProgressDetail.textContent = 'Fetching rows from Google Sheets...';
      }

      try {
        const res = await apiFetch('/api/import-google-sheet', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ sheet_url: url, lead_source: selectedCat })
        });
        const result = await res.json();
        if (result.success) {
          if (importModalProgressBar) importModalProgressBar.style.width = '100%';
          if (importModalProgressPct) importModalProgressPct.textContent = '100%';
          if (importModalProgressLabel) importModalProgressLabel.textContent = 'Import Complete!';
          if (importModalProgressDetail) {
            importModalProgressDetail.textContent = `Processed ${result.total_rows || result.count} rows: ${result.count} leads saved.`;
          }
          showToast(result.message || 'Google Sheet leads imported successfully!', 'success');
          displayImportResultSummary(result);
        } else {
          showToast(result.error || 'Failed to import Google Sheet', 'error');
          if (importModalProgressContainer) importModalProgressContainer.style.display = 'none';
        }
      } catch (err) {
        showToast('Error importing Google Sheet: ' + err.message, 'error');
        if (importModalProgressContainer) importModalProgressContainer.style.display = 'none';
      } finally {
        confirmGsheetImportBtn.disabled = false;
        confirmGsheetImportBtn.innerHTML = `<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><polyline points="20 6 9 17 4 12"></polyline></svg><span>Import Leads From Google Sheet Link</span>`;
      }
    });
  }

  // Global Undo Import Helper
  async function executeUndoImport(jobId, callback) {
    if (!jobId) return;
    try {
      const res = await apiFetch('/api/import-undo', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ job_id: jobId })
      });
      const data = await res.json();
      if (data.success) {
        showToast(data.message || `Import #${jobId} undone successfully. ${data.count} leads removed.`, 'success');
        fetchLeads();
        fetchStats();
        if (callback) callback();
      } else {
        showToast(data.error || 'Failed to undo import', 'error');
      }
    } catch (err) {
      showToast('Error undoing import: ' + err.message, 'error');
    }
  }

  // Display Import Result Summary Card (Stays visible with full metrics & stage breakdown)
  function displayImportResultSummary(result) {
    const summaryCard = document.getElementById('import-result-summary-card');
    if (!summaryCard) return;

    const totalEl = document.getElementById('result-total-rows');
    const impEl = document.getElementById('result-imported-rows');
    const skipEl = document.getElementById('result-skipped-rows');
    const catEl = document.getElementById('result-category');
    const stagesCont = document.getElementById('result-stages-container');
    const viewBtnText = document.getElementById('result-view-leads-text');
    const undoBtn = document.getElementById('result-undo-btn');

    if (totalEl) totalEl.textContent = result.total_rows || result.count || 0;
    if (impEl) impEl.textContent = result.count || 0;
    if (skipEl) skipEl.textContent = result.skipped || 0;
    if (catEl) catEl.textContent = result.source || 'General';
    if (viewBtnText) viewBtnText.textContent = `View All ${result.count || 0} Imported Leads in Table`;

    // Configure Undo Button
    if (undoBtn) {
      const hasLeadsToUndo = result.job_id && (result.count > 0 || result.created_count > 0);
      if (hasLeadsToUndo) {
        undoBtn.style.display = 'inline-flex';
        const undoCount = result.count || result.created_count || 0;
        undoBtn.innerHTML = `↩️ Undo This Import (${undoCount} Leads)`;
        undoBtn.onclick = async () => {
          if (!confirm(`Are you sure you want to rollback and remove ${undoCount} newly imported leads from this batch?`)) {
            return;
          }
          undoBtn.disabled = true;
          undoBtn.innerHTML = `<span>Rolling back...</span>`;
          await executeUndoImport(result.job_id, () => {
            summaryCard.style.display = 'none';
            closeImportModal();
          });
        };
      } else {
        undoBtn.style.display = 'none';
      }
    }

    if (stagesCont) {
      stagesCont.innerHTML = '';
      const stages = result.stages_breakdown || {};
      const stageKeys = Object.keys(stages);
      if (stageKeys.length === 0) {
        stagesCont.innerHTML = '<span style="font-size:0.75rem; color:#64748b;">All leads imported</span>';
      } else {
        const stageColors = {
          'Follow Up': { bg: '#e8fad5', text: '#081e42', border: '#bae6fd' },
          'Callback required': { bg: '#e8fad5', text: '#0b2c5f', border: '#bae6fd' },
          'DNP': { bg: '#e8fad5', text: '#081e42', border: '#d4f5b0' },
          'Visit Schedule': { bg: '#fef3c7', text: '#b45309', border: '#fde68a' },
          'Interested': { bg: '#ecfdf5', text: '#047857', border: '#a7f3d0' },
          'Visit Done': { bg: '#e8fad5', text: '#081e42', border: '#d4f5b0' },
          'Enrolled': { bg: '#dcfce7', text: '#15803d', border: '#bbf7d0' },
          'Already Enrolled': { bg: '#ccfbf1', text: '#0f766e', border: '#99f6e4' },
          'Area Issue': { bg: '#fee2e2', text: '#b91c1c', border: '#fecaca' },
          'Not Interested': { bg: '#fee2e2', text: '#b91c1c', border: '#fca5a5' },
          'Wrong Number': { bg: '#fee2e2', text: '#991b1b', border: '#fca5a5' },
          'Out of Service': { bg: '#f1f5f9', text: '#475569', border: '#cbd5e1' },
          'Switch Off': { bg: '#f4fceb', text: '#081e42', border: '#d4f5b0' },
          'New Lead': { bg: '#f1f5f9', text: '#334155', border: '#cbd5e1' }
        };
        stageKeys.forEach(st => {
          const col = stageColors[st] || { bg: '#f1f5f9', text: '#334155', border: '#cbd5e1' };
          const badge = document.createElement('span');
          badge.style.cssText = `display:inline-flex; align-items:center; gap:4px; padding:4px 10px; border-radius:8px; font-size:0.78rem; font-weight:700; background:${col.bg}; color:${col.text}; border:1px solid ${col.border};`;
          badge.textContent = `${st}: ${stages[st]}`;
          stagesCont.appendChild(badge);
        });
      }
    }

    summaryCard.style.display = 'block';

    // Hook View Leads in Table Button
    const viewBtn = document.getElementById('result-view-leads-btn');
    if (viewBtn) {
      viewBtn.onclick = () => {
        summaryCard.style.display = 'none';
        closeImportModal();

        // Reset category and stage filters so user sees all imported leads immediately!
        if (filterSource) filterSource.value = 'all';
        if (filterStage) filterStage.value = 'all';
        if (searchInput) searchInput.value = '';
        state.source = 'all';
        state.stage = 'all';
        state.search = '';
        state.call_status = 'all';

        if (btnTabAll) {
          btnTabAll.click();
        } else {
          fetchLeads();
        }
        fetchSalesPersons();
        fetchStats();
      };
    }

    const closeSummaryBtn = document.getElementById('result-close-btn');
    if (closeSummaryBtn) {
      closeSummaryBtn.onclick = () => {
        summaryCard.style.display = 'none';
        closeImportModal();
        fetchLeads();
        fetchStats();
      };
    }
  }

  // ==========================================================================
  // Data Import Status & History Modal Logic
  // ==========================================================================
  function openImportHistoryModal() {
    closeToolsMenu();
    if (importHistoryModal) {
      importHistoryModal.style.display = 'flex';
      loadImportStatus();
      loadImportHistory();
    }
  }

  function closeImportHistoryModal() {
    if (importHistoryModal) {
      importHistoryModal.style.display = 'none';
    }
  }

  if (importHistoryMenuBtn) {
    importHistoryMenuBtn.addEventListener('click', () => {
      closeToolsMenu();
      openImportHistoryModal();
    });
  }

  if (importHistoryModalCloseBtn) {
    importHistoryModalCloseBtn.addEventListener('click', closeImportHistoryModal);
  }

  if (importHistoryModal) {
    importHistoryModal.addEventListener('click', (e) => {
      if (e.target === importHistoryModal) {
        closeImportHistoryModal();
      }
    });
  }

  if (btnRefreshImportStatus) {
    btnRefreshImportStatus.addEventListener('click', () => {
      loadImportStatus();
      loadImportHistory();
      showToast('Import status refreshed', 'info');
    });
  }

  if (btnOpenNewImportFromHistory) {
    btnOpenNewImportFromHistory.addEventListener('click', () => {
      closeImportHistoryModal();
      openImportModal();
    });
  }

  if (importModalViewHistoryBtn) {
    importModalViewHistoryBtn.addEventListener('click', () => {
      closeImportModal();
      openImportHistoryModal();
    });
  }

  async function loadImportStatus() {
    try {
      const res = await apiFetch('/api/import-status');
      const data = await res.json();
      if (!data.success) return;

      const job = data.job;
      if (!job) {
        if (liveImportBadge) {
          liveImportBadge.className = 'import-status-badge status-badge-idle';
          liveImportBadge.textContent = 'IDLE';
        }
        if (liveImportLabel) liveImportLabel.textContent = 'No previous imports recorded';
        if (liveImportPct) liveImportPct.textContent = '0%';
        if (liveImportProgressBar) liveImportProgressBar.style.width = '0%';
        if (liveImportFile) liveImportFile.textContent = 'None';
        if (liveImportCat) liveImportCat.textContent = '-';
        if (liveImportTotal) liveImportTotal.textContent = '0';
        if (liveImportImported) liveImportImported.textContent = '0';
        if (liveImportSkipped) liveImportSkipped.textContent = '0';
        return;
      }

      const isProgress = job.status === 'In Progress';
      const isFailed = job.status === 'Failed';
      const isCompleted = job.status === 'Completed';

      if (liveImportBadge) {
        if (isProgress) {
          liveImportBadge.className = 'import-status-badge status-badge-progress';
          liveImportBadge.textContent = 'IN PROGRESS';
        } else if (isFailed) {
          liveImportBadge.className = 'import-status-badge status-badge-failed';
          liveImportBadge.textContent = 'FAILED';
        } else {
          liveImportBadge.className = 'import-status-badge status-badge-completed';
          liveImportBadge.textContent = 'COMPLETED';
        }
      }

      const pct = job.progress_percent || (isCompleted ? 100 : 0);
      if (liveImportPct) liveImportPct.textContent = `${pct}%`;
      if (liveImportProgressBar) liveImportProgressBar.style.width = `${pct}%`;

      if (liveImportLabel) {
        if (isProgress) {
          liveImportLabel.textContent = `Importing rows in progress (${pct}%)...`;
        } else if (isFailed) {
          liveImportLabel.textContent = `Import failed: ${job.error_message || 'Unknown error'}`;
        } else {
          liveImportLabel.textContent = `Last import completed successfully (100%)`;
        }
      }

      if (liveImportFile) liveImportFile.textContent = job.filename || 'Unknown';
      if (liveImportCat) liveImportCat.textContent = job.category || 'General';
      if (liveImportTotal) liveImportTotal.textContent = job.total_rows || 0;
      if (liveImportImported) liveImportImported.textContent = job.imported_rows || 0;
      if (liveImportSkipped) liveImportSkipped.textContent = job.skipped_rows || 0;

    } catch (e) {
      console.warn('Error loading import status:', e);
    }
  }

  async function loadImportHistory() {
    if (!importHistoryTbody) return;
    try {
      const res = await apiFetch('/api/import-history');
      const data = await res.json();
      if (!data.success || !data.history) {
        importHistoryTbody.innerHTML = `<tr><td colspan="8" style="text-align:center; padding:1.5rem; color:#dc2626;">Failed to load import history</td></tr>`;
        return;
      }

      if (data.history.length === 0) {
        importHistoryTbody.innerHTML = `<tr><td colspan="8" style="text-align:center; padding:1.5rem; color:#64748b;">No import history yet. Upload a CSV to get started.</td></tr>`;
        return;
      }

      let html = '';
      data.history.forEach(item => {
        let badgeClass = 'status-badge-completed';
        if (item.status === 'In Progress') badgeClass = 'status-badge-progress';
        else if (item.status === 'Failed') badgeClass = 'status-badge-failed';
        else if (item.status === 'Undone') badgeClass = 'status-badge-failed';

        // Format date string nicely
        let dateStr = item.created_at || '';
        if (dateStr) {
          try {
            const d = new Date(dateStr);
            dateStr = d.toLocaleDateString() + ' ' + d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
          } catch (e) {}
        }

        let actionCol = '<span style="color:#94a3b8; font-size:0.75rem;">-</span>';
        if (item.status === 'Completed' && (item.imported_rows > 0)) {
          actionCol = `<button type="button" class="btn btn-xs btn-outline btn-undo-job" data-job-id="${item.id}" data-count="${item.imported_rows}" style="color:#dc2626; border-color:#fca5a5; font-weight:700; padding:2px 8px;" title="Rollback this import">↩️ Undo</button>`;
        } else if (item.status === 'Undone') {
          actionCol = `<span style="font-size:0.75rem; color:#dc2626; font-weight:700; background:#fef2f2; padding:2px 6px; border-radius:8px; border:1px solid #fecaca;">Rolled Back</span>`;
        }

        html += `
          <tr>
            <td style="font-weight: 600; font-size: 0.77rem; color: #475569; white-space: nowrap;">${escapeHtml(dateStr)}</td>
            <td style="font-weight: 700; color: #1e293b; max-width: 180px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap;" title="${escapeHtml(item.filename)}">
              📄 ${escapeHtml(item.filename || 'data.csv')}
            </td>
            <td><span class="info-pill" style="font-size: 0.72rem;">${escapeHtml(item.category || 'General')}</span></td>
            <td style="font-weight: 600;">${item.total_rows || 0}</td>
            <td style="font-weight: 700; color: #16a34a;">${item.imported_rows || 0}</td>
            <td style="font-weight: 600; color: #64748b;">${item.skipped_rows || 0}</td>
            <td>
              <span class="import-status-badge ${badgeClass}">${escapeHtml(item.status || 'Completed')}</span>
            </td>
            <td style="text-align: center;">
              ${actionCol}
            </td>
          </tr>
        `;
      });

      importHistoryTbody.innerHTML = html;
    } catch (e) {
      console.warn('Error loading import history:', e);
      importHistoryTbody.innerHTML = `<tr><td colspan="8" style="text-align:center; padding:1.5rem; color:#dc2626;">Error loading history: ${escapeHtml(e.message)}</td></tr>`;
    }
  }

  // Handle undo button clicks from import history list
  if (importHistoryTbody) {
    importHistoryTbody.addEventListener('click', async (e) => {
      const btn = e.target.closest('.btn-undo-job');
      if (!btn) return;
      const jobId = btn.dataset.jobId;
      const count = btn.dataset.count;
      if (!confirm(`Are you sure you want to rollback Import #${jobId} and delete its ${count} leads from CRM?`)) {
        return;
      }
      btn.disabled = true;
      btn.textContent = 'Rolling back...';
      await executeUndoImport(jobId, () => {
        loadImportHistory();
        loadImportStatus();
      });
    });
  }

  function escapeHtml(str) {
    if (!str) return '';
    return String(str)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#039;');
  }

  // ==========================================================================
  // Interactive Chatbot Assistant Logic
  // ==========================================================================
  const chatbotLauncher = document.getElementById('chatbot-launcher');
  const chatbotHeaderBtn = document.getElementById('chatbot-header-btn');
  const chatbotWindow = document.getElementById('chatbot-window');
  const chatbotCloseBtn = document.getElementById('chatbot-close-btn');
  const chatbotClearBtn = document.getElementById('chatbot-clear-btn');
  const chatbotMessages = document.getElementById('chatbot-messages');
  const chatbotForm = document.getElementById('chatbot-form');
  const chatbotInput = document.getElementById('chatbot-input');

  function openChatbot() {
    if (chatbotWindow) {
      chatbotWindow.style.display = 'flex';
      if (chatbotMessages && chatbotMessages.children.length === 0) {
        initChatbotGreeting();
      }
      setTimeout(() => {
        if (chatbotInput) chatbotInput.focus();
      }, 150);
    }
  }

  function closeChatbot() {
    if (chatbotWindow) chatbotWindow.style.display = 'none';
  }

  if (chatbotLauncher) chatbotLauncher.addEventListener('click', openChatbot);
  if (chatbotHeaderBtn) chatbotHeaderBtn.addEventListener('click', openChatbot);
  if (chatbotCloseBtn) chatbotCloseBtn.addEventListener('click', closeChatbot);

  function formatTimeNow() {
    const d = new Date();
    return d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
  }

  function parseMarkdown(text) {
    if (!text) return '';
    let parsed = escapeHtml(text);
    // Bold: **text**
    parsed = parsed.replace(/\*\*(.*?)\*\*/g, '<strong>$1</strong>');
    // Italics: *text*
    parsed = parsed.replace(/\*(.*?)\*/g, '<em>$1</em>');
    // Bullet points: • or -
    const lines = parsed.split('\n');
    let inList = false;
    let result = '';

    for (let line of lines) {
      const trimmed = line.trim();
      if (trimmed.startsWith('• ') || trimmed.startsWith('- ')) {
        if (!inList) {
          result += '<ul>';
          inList = true;
        }
        result += `<li>${trimmed.substring(2)}</li>`;
      } else {
        if (inList) {
          result += '</ul>';
          inList = false;
        }
        if (trimmed) {
          result += `<p>${trimmed}</p>`;
        }
      }
    }
    if (inList) result += '</ul>';
    return result;
  }

  let chatbotFilterContext = null;

  function applyBotFilterToDashboard(filterKeyword, listType) {
    closeChatbot();
    clearActiveMetricCards();

    // Reset other filters that might restrict search
    if (filterSalesPerson) filterSalesPerson.value = 'all';
    state.salesPerson = '';
    if (filterCity) filterCity.value = 'all';
    state.city = '';
    if (filterProgram) filterProgram.value = '';
    state.program = '';
    if (filterCenter) filterCenter.value = '';
    state.center = '';
    if (filterDatePreset) filterDatePreset.value = 'all';
    state.datePreset = 'all';
    state.startDate = '';
    state.endDate = '';

    // Switch to All Numbers view mode
    state.callStatus = 'all';
    [btnTabNew, btnTabCompleted, btnTabAll].forEach(b => b.classList.remove('active'));
    btnTabAll.classList.add('active');
    stageChipsContainer.style.display = 'flex';
    activateStageChip('all');
    state.stage = 'all';

    const rawKw = (filterKeyword || '').trim();
    const isPendingKW = ['pending', 'pending payment', 'pending payments'].includes(rawKw.toLowerCase());

    if (isPendingKW) {
      state.search = '';
      if (globalSearch) {
        globalSearch.value = '';
        clearSearchBtn.style.display = 'none';
      }
      if (listType === 'complete') {
        state.source = 'Complete Payment';
        if (filterSource) filterSource.value = 'Complete Payment';
        state.paymentStatus = 'complete';
        state.hasPaid = true;
        tableModeTitle.textContent = 'Completed Payments (Enrolled)';
      } else if (listType === 'pending') {
        state.source = 'Pending Payment';
        if (filterSource) filterSource.value = 'Pending Payment';
        state.paymentStatus = 'pending';
        state.hasPaid = false;
        tableModeTitle.textContent = 'Pending Payments (Unpaid Attempted Payments)';
      } else {
        state.source = 'all_pending_category';
        if (filterSource) filterSource.value = 'all_pending_category';
        state.paymentStatus = 'all';
        state.hasPaid = false;
        tableModeTitle.textContent = 'All Pending Payment Category Leads';
      }
    } else {
      state.search = rawKw;
      if (globalSearch) {
        globalSearch.value = rawKw;
        clearSearchBtn.style.display = 'block';
      }

      if (listType === 'pending') {
        state.source = 'Pending Payment';
        if (filterSource) filterSource.value = 'Pending Payment';
        state.paymentStatus = 'pending';
        state.hasPaid = false;
        tableModeTitle.textContent = `Pending Payments: "${rawKw}"`;
      } else if (listType === 'complete') {
        state.source = 'Complete Payment';
        if (filterSource) filterSource.value = 'Complete Payment';
        state.paymentStatus = 'complete';
        state.hasPaid = true;
        tableModeTitle.textContent = `Completed Payments: "${rawKw}"`;
      } else {
        state.source = 'all';
        if (filterSource) filterSource.value = 'all';
        state.paymentStatus = 'all';
        state.hasPaid = false;
        tableModeTitle.textContent = `All Leads: "${rawKw}"`;
      }
    }

    updateCenterFilterVisibility();
    state.currentPage = 1;

    fetchLeads();
    fetchStats();

    const typeTitle = listType === 'pending' ? 'Pending Payments' : (listType === 'complete' ? 'Completed Payments' : 'All Leads');
    showToast('success', `Filtered dashboard for "${rawKw}" (${typeTitle})`);

    const tableCard = document.querySelector('.table-card');
    if (tableCard) {
      tableCard.scrollIntoView({ behavior: 'smooth', block: 'start' });
    }
  }

  function appendChatMessage(sender, rawText, actionObj = null, optionsArr = null) {
    if (!chatbotMessages) return;
    const msgEl = document.createElement('div');
    msgEl.className = `chat-msg ${sender}`;

    const bubbleEl = document.createElement('div');
    bubbleEl.className = 'chat-bubble';
    bubbleEl.innerHTML = parseMarkdown(rawText);

    // If options are provided (3 list choices: Pending, Complete, All)
    if (optionsArr && Array.isArray(optionsArr) && optionsArr.length > 0) {
      const optionsWrap = document.createElement('div');
      optionsWrap.className = 'chat-options-group';

      optionsArr.forEach(opt => {
        const optBtn = document.createElement('button');
        optBtn.type = 'button';
        optBtn.className = 'chat-option-btn';
        optBtn.innerHTML = `
          <span class="chat-option-label">${escapeHtml(opt.label)}</span>
          ${opt.badge ? `<span class="chat-option-badge">${escapeHtml(opt.badge)}</span>` : ''}
        `;
        optBtn.addEventListener('click', () => {
          // 1. Immediately apply the filter directly to dashboard table!
          applyBotFilterToDashboard(opt.filter_keyword, opt.list_type);
          // 2. Also log selection in chatbot
          sendChatbotQuery(opt.label, {
            keyword: opt.filter_keyword,
            list_type: opt.list_type
          });
        });
        optionsWrap.appendChild(optBtn);
      });

      bubbleEl.appendChild(optionsWrap);
    }

    // If there is an action button
    if (actionObj && actionObj.label) {
      const btnWrap = document.createElement('div');
      btnWrap.className = 'chat-action-btn-wrap';

      if (actionObj.action === 'explore_dashboard') {
        const exploreBtn = document.createElement('button');
        exploreBtn.type = 'button';
        exploreBtn.className = 'chat-action-btn chat-explore-btn';
        exploreBtn.innerHTML = `<span>${escapeHtml(actionObj.label)}</span>`;
        exploreBtn.addEventListener('click', () => {
          applyBotFilterToDashboard(actionObj.filter_keyword, actionObj.list_type);
        });
        btnWrap.appendChild(exploreBtn);
      } else if (actionObj.action === 'whatsapp_dev' || actionObj.url) {
        const a = document.createElement('a');
        a.className = 'chat-action-btn btn-whatsapp';
        a.href = actionObj.url || 'https://wa.me/917973799859';
        a.target = '_blank';
        a.innerHTML = escapeHtml(actionObj.label);
        btnWrap.appendChild(a);
      } else if (actionObj.action === 'open_import') {
        const btn = document.createElement('button');
        btn.type = 'button';
        btn.className = 'chat-action-btn btn-regular';
        btn.textContent = actionObj.label;
        btn.addEventListener('click', () => {
          closeChatbot();
          openImportModal();
        });
        btnWrap.appendChild(btn);
      } else if (actionObj.action === 'sync_sheet') {
        const btn = document.createElement('button');
        btn.type = 'button';
        btn.className = 'chat-action-btn btn-regular';
        btn.textContent = actionObj.label;
        btn.addEventListener('click', () => {
          syncGsheetBtn.click();
        });
        btnWrap.appendChild(btn);
      } else if (actionObj.action === 'export_excel') {
        const btn = document.createElement('button');
        btn.type = 'button';
        btn.className = 'chat-action-btn btn-regular';
        btn.textContent = actionObj.label;
        btn.addEventListener('click', () => {
          const expToken = localStorage.getItem('tida_auth_token'); window.location.href = '/api/export-excel' + (expToken ? '?auth_token=' + encodeURIComponent(expToken) : '');
        });
        btnWrap.appendChild(btn);
      } else if (actionObj.action === 'open_lead_modal') {
        const btn = document.createElement('button');
        btn.type = 'button';
        btn.className = 'chat-action-btn btn-regular';
        btn.textContent = actionObj.label;
        btn.addEventListener('click', () => {
          closeChatbot();
          openLeadModal(actionObj.lead_id);
        });
        btnWrap.appendChild(btn);

        if (actionObj.phone) {
          const waBtn = document.createElement('a');
          waBtn.className = 'chat-action-btn btn-whatsapp';
          waBtn.href = `https://wa.me/${formatWaPhone(actionObj.phone)}`;
          waBtn.target = '_blank';
          waBtn.textContent = '💬 WhatsApp Customer';
          btnWrap.appendChild(waBtn);
        }
      }

      bubbleEl.appendChild(btnWrap);
    }

    const timeEl = document.createElement('span');
    timeEl.className = 'chat-time';
    timeEl.textContent = formatTimeNow();

    msgEl.appendChild(bubbleEl);
    msgEl.appendChild(timeEl);
    chatbotMessages.appendChild(msgEl);
    chatbotMessages.scrollTop = chatbotMessages.scrollHeight;
  }

  function initChatbotGreeting() {
    chatbotFilterContext = null;
    appendChatMessage('bot', "Hello! 👋 I am your **Lead Care Assistant**.\n\n• **Smart Filter Search**: Type any sport (`Badminton leads`, `Football`, `Martial Arts`), city (`Patiala`, `Moga`), or status (`Pending Payments`).\n• **3 List Choices & Explore**: I will ask if you want **Pending Payments**, **Complete Payments**, or **All Leads**, then provide a button to explore them in your Dashboard!\n• **Customer Lookup**: Enter any 10-digit phone number for customer details and notes history.\n\nTry entering a filter or clicking any suggested chip below!");
  }

  async function sendChatbotQuery(queryText, customContext = null) {
    if (!queryText || !queryText.trim()) return;
    const userText = queryText.trim();
    if (chatbotInput) chatbotInput.value = '';

    appendChatMessage('user', userText);

    // Show typing dots
    const typingIndicator = document.createElement('div');
    typingIndicator.className = 'chat-msg bot typing-msg';
    typingIndicator.innerHTML = `
      <div class="chat-bubble">
        <div class="typing-dots">
          <span></span><span></span><span></span>
        </div>
      </div>
    `;
    chatbotMessages.appendChild(typingIndicator);
    chatbotMessages.scrollTop = chatbotMessages.scrollHeight;

    const contextPayload = customContext || chatbotFilterContext || null;

    try {
      const res = await apiFetch('/api/chatbot', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          message: userText,
          filter_context: contextPayload,
          list_type: customContext && customContext.list_type ? customContext.list_type : undefined
        })
      });
      const data = await res.json();
      typingIndicator.remove();

      if (data.filter_detected && data.filter_keyword) {
        chatbotFilterContext = {
          keyword: data.filter_keyword,
          counts: data.counts
        };
      } else if (data.action === 'explore_dashboard') {
        chatbotFilterContext = null;
      }

      let actionObj = null;
      if (data.action) {
        actionObj = {
          action: data.action,
          label: data.action_label || 'Click Here',
          url: data.url,
          lead_id: data.lead_id,
          phone: data.phone,
          filter_keyword: data.filter_keyword,
          list_type: data.list_type
        };
      }
      appendChatMessage('bot', data.reply || "I couldn't process that. Please ask my Developer.", actionObj, data.options || null);
    } catch (err) {
      typingIndicator.remove();
      appendChatMessage('bot', "Sorry, I had trouble connecting to the server. Please contact my Developer at 7973799859.", {
        action: 'whatsapp_dev',
        label: '💬 WhatsApp Developer (7973799859)',
        url: 'https://wa.me/917973799859?text=Hi%20Developer%2C%20chatbot%20connection%20error'
      });
    }
  }

  if (chatbotForm) {
    chatbotForm.addEventListener('submit', (e) => {
      e.preventDefault();
      if (chatbotInput) sendChatbotQuery(chatbotInput.value);
    });
  }

  if (chatbotClearBtn) {
    chatbotClearBtn.addEventListener('click', () => {
      if (chatbotMessages) {
        chatbotMessages.innerHTML = '';
        initChatbotGreeting();
      }
    });
  }

  // Suggestion chips click
  document.querySelectorAll('.chat-chip').forEach(chip => {
    chip.addEventListener('click', () => {
      const q = chip.getAttribute('data-query');
      if (q) sendChatbotQuery(q);
    });
  });

  // ==========================================================================
  // QR Code Scan to Call Modal Handlers
  // ==========================================================================
  const qrCallModal = document.getElementById('qr-call-modal');
  const qrModalLeadName = document.getElementById('qr-modal-lead-name');
  const qrModalPhone = document.getElementById('qr-modal-phone');
  const qrCodeCanvasContainer = document.getElementById('qr-code-canvas-container');
  const qrModalCopyBtn = document.getElementById('qr-modal-copy-btn');
  const qrCopyBtnText = document.getElementById('qr-copy-btn-text');
  const qrModalWaLink = document.getElementById('qr-modal-wa-link');
  const qrModalTelLink = document.getElementById('qr-modal-tel-link');
  const qrCallModalCloseBtn = document.getElementById('qr-call-modal-close-btn');

  function showQrCallModal(phone, leadName) {
    if (!phone) return;
    const cleanP = cleanPhone(phone);
    if (!cleanP) return;

    // Strip country code (+91, 91, leading 0) so the QR code encodes the pure 10-digit phone number
    const localNum = stripCountryCode(cleanP) || cleanP.replace(/[^0-9]/g, '');
    const telUri = `tel:${localNum}`;

    if (qrModalLeadName) qrModalLeadName.textContent = leadName || 'Prospect';
    if (qrModalPhone) qrModalPhone.textContent = localNum;
    if (qrCopyBtnText) qrCopyBtnText.textContent = 'Copy';

    if (qrModalWaLink) qrModalWaLink.href = `https://wa.me/${formatWaPhone(cleanP)}`;
    if (qrModalTelLink) qrModalTelLink.href = telUri;

    if (qrCodeCanvasContainer) {
      qrCodeCanvasContainer.innerHTML = '';
      let rendered = false;
      if (typeof QRCode !== 'undefined') {
        try {
          new QRCode(qrCodeCanvasContainer, {
            text: telUri,
            width: 220,
            height: 220,
            colorDark: '#0f172a',
            colorLight: '#ffffff',
            correctLevel: QRCode.CorrectLevel.M
          });
          rendered = true;
        } catch (err) {
          console.warn('QRCode JS generation failed, using fallback:', err);
        }
      }
      if (!rendered) {
        qrCodeCanvasContainer.innerHTML = `<img src="https://api.qrserver.com/v1/create-qr-code/?size=220x220&data=${encodeURIComponent(telUri)}" alt="Scan to Call" style="width:220px;height:220px;border-radius:8px;display:block;" />`;
      }
    }

    if (qrCallModal) qrCallModal.style.display = 'flex';
  }

  function closeQrCallModal() {
    if (qrCallModal) qrCallModal.style.display = 'none';
  }

  if (qrCallModalCloseBtn) {
    qrCallModalCloseBtn.addEventListener('click', closeQrCallModal);
  }

  if (qrCallModal) {
    qrCallModal.addEventListener('click', (e) => {
      if (e.target === qrCallModal) closeQrCallModal();
    });
  }

  document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape' && qrCallModal && qrCallModal.style.display !== 'none') {
      closeQrCallModal();
    }
  });

  if (qrModalCopyBtn) {
    qrModalCopyBtn.addEventListener('click', () => {
      const p = qrModalPhone ? qrModalPhone.textContent : '';
      if (!p) return;
      navigator.clipboard.writeText(p).then(() => {
        if (qrCopyBtnText) qrCopyBtnText.textContent = 'Copied!';
        showToast('Phone number copied to clipboard', 'info');
        setTimeout(() => {
          if (qrCopyBtnText) qrCopyBtnText.textContent = 'Copy';
        }, 2000);
      }).catch(() => {
        showToast('Failed to copy', 'error');
      });
    });
  }

  // Initial Sync and Boot
  let isBooted = false;
  async function boot() {
    if (isBooted) {
      fetchSalesPersons();
      fetchCenters();
      fetchCities();
      fetchSchools();
      fetchLeads();
      fetchStats();
      return;
    }
    isBooted = true;
    // 0. Fetch initial dropdown and team data once on startup
    await Promise.all([fetchSalesPersons(), fetchCenters(), fetchCities(), fetchSchools()]);
    updateCenterFilterVisibility();

    // 1. Fetch leads and stats directly without triggering a full heavy sheet sync on every page boot
    fetchLeads();
    fetchStats();
    fetchNotifications().then(() => {
      checkTenMinuteReminders();
    });

    // 2. Poll every 45 seconds for active users only (skips background/hidden tabs to save resources)
    setInterval(() => {
      if (document.hidden) return;
      fetchStats();
      fetchNotifications().then(() => {
        checkTenMinuteReminders();
      });
    }, 45000);

    // Check reminders every 15 seconds in memory for alerts
    setInterval(() => {
      if (!document.hidden) {
        checkTenMinuteReminders();
      }
    }, 15000);
  }

  // =========================================================================
  // SUPER ADMIN DEDICATED VIEW LOGIC
  // =========================================================================
  let saAllUsers = [];
  let saActiveFilter = 'all';

  async function loadSuperAdminUsers() {
    const tbody = document.getElementById('sa-users-tbody');
    if (!tbody) return;
    try {
      const res = await apiFetch('/api/users');
      if (!res.ok) throw new Error('Failed to load roles');
      saAllUsers = await res.json();
      renderSuperAdminUsers();
    } catch (err) {
      console.error('Super Admin load users error:', err);
      tbody.innerHTML = '<tr><td colspan="9" style="text-align:center; padding:1.5rem; color:#dc2626;">Failed to load roles.</td></tr>';
    }
  }

  function renderSuperAdminUsers() {
    const tbody = document.getElementById('sa-users-tbody');
    if (!tbody) return;

    const managed = saAllUsers.filter(u => !(u.role || '').toLowerCase().includes('super'));
    const adminsCount = managed.filter(u => (u.role || '').toLowerCase() === 'admin').length;
    const teamCount = managed.filter(u => (u.role || '').toLowerCase() !== 'admin').length;
    const blockedCount = managed.filter(u => u.is_active === 0).length;

    const elTotal = document.getElementById('sa-stat-total');
    const elAdmins = document.getElementById('sa-stat-admins');
    const elTeam = document.getElementById('sa-stat-team');
    const elBlocked = document.getElementById('sa-stat-blocked');
    if (elTotal) elTotal.textContent = managed.length;
    if (elAdmins) elAdmins.textContent = adminsCount;
    if (elTeam) elTeam.textContent = teamCount;
    if (elBlocked) elBlocked.textContent = blockedCount;

    const searchQ = (document.getElementById('sa-search-input')?.value || '').trim().toLowerCase();
    const filtered = managed.filter(u => {
      const r = (u.role || '').toLowerCase();
      if (saActiveFilter === 'Admin' && r !== 'admin') return false;
      if (saActiveFilter === 'Sales Person' && r === 'admin') return false;
      if (saActiveFilter === 'blocked' && u.is_active !== 0) return false;
      if (searchQ) {
        const hay = `${u.name || ''} ${u.email || ''} ${u.role || ''} ${u.sales_person_name || ''}`.toLowerCase();
        if (!hay.includes(searchQ)) return false;
      }
      return true;
    });

    if (!filtered.length) {
      tbody.innerHTML = '<tr><td colspan="9" style="text-align:center; padding:1.5rem; color:var(--text-muted);">No matching roles found.</td></tr>';
      return;
    }

    tbody.innerHTML = filtered.map((u, idx) => {
      const isAdm = (u.role || '').toLowerCase() === 'admin';
      const displayName = u.name || u.sales_person_name || 'User';
      const initials = displayName.split(/\s+/).filter(Boolean).slice(0, 2).map(w => w[0].toUpperCase()).join('') || 'U';
      const roleBadge = isAdm
        ? '<span class="user-badge-role admin">👑 Admin</span>'
        : '<span class="user-badge-role sales">👤 Team</span>';
      const isBlocked = u.is_active === 0;
      const statusBadge = isBlocked
        ? '<span class="sa-status-badge sa-status-blocked">● Blocked</span>'
        : '<span class="sa-status-badge sa-status-active">● Active</span>';
      const pwdText = u.plain_password ? escapeHtml(u.plain_password) : '••••••';
      const toggleLabel = isBlocked ? '✅ Unblock' : '🚫 Block';
      const toggleStyle = isBlocked
        ? 'color:#047857; border-color:#a7f3d0; background:#ecfdf5;'
        : 'color:#b91c1c; border-color:#fecaca; background:#fef2f2;';

      return `
        <tr>
          <td style="color:var(--text-muted); font-weight:600;">${idx + 1}</td>
          <td>
            <div class="sa-member-cell">
              <span class="sa-avatar ${isAdm ? '' : 'team'}">${escapeHtml(initials)}</span>
              <div>
                <div style="font-weight:700; color:var(--text-main);">${escapeHtml(displayName)}</div>
                ${!isAdm && u.sales_person_name ? `<div style="font-size:0.72rem; color:var(--text-muted);">Sheet: ${escapeHtml(u.sales_person_name)}</div>` : ''}
              </div>
            </div>
          </td>
          <td>${roleBadge}</td>
          <td style="font-size:0.82rem; font-weight:600; color:var(--text-main);">
            ${u.organisation ? `<span>${escapeHtml(u.organisation)}</span> <button type="button" class="btn btn-outline btn-sm sa-view-org-btn" data-org="${escapeHtml(u.organisation)}" style="font-size:0.7rem; padding:1px 6px; margin-left:4px;" title="View this Organisation's Lead Data">📊 View Data</button>` : '<span style="color:var(--text-muted);">—</span>'}
          </td>
          <td>
            <span style="font-family:monospace; font-size:0.82rem;">${escapeHtml(u.email)}</span>
            <button type="button" class="sa-copy-btn" data-copy="${escapeHtml(u.email)}" title="Copy Email">📋</button>
          </td>
          <td>
            <span class="sa-pwd-pill">
              <span class="sa-pwd-val" data-pwd="${pwdText}" data-shown="0">••••••</span>
              <button type="button" class="sa-toggle-pwd-btn" title="Show/Hide Password" style="background:none;border:none;cursor:pointer;font-size:0.8rem;">👁️</button>
              ${u.plain_password ? `<button type="button" class="sa-copy-btn" data-copy="${pwdText}" title="Copy Password">📋</button>` : ''}
            </span>
          </td>
          <td style="font-size:0.78rem; color:var(--text-muted);">${escapeHtml(u.created_by || 'system')}</td>
          <td>${statusBadge}</td>
          <td style="text-align:right; white-space:nowrap;">
            <button type="button" class="btn btn-outline btn-sm sa-reset-pwd-btn" data-id="${u.id}" data-email="${escapeHtml(u.email)}" title="Reset Password" style="font-size:0.74rem; margin-right:4px;">🔑 Reset</button>
            <button type="button" class="btn btn-outline btn-sm sa-block-btn" data-id="${u.id}" data-active="${u.is_active}" data-email="${escapeHtml(u.email)}" style="font-size:0.74rem; ${toggleStyle}">${toggleLabel}</button>
            <button type="button" class="btn btn-outline btn-sm sa-del-btn" data-id="${u.id}" data-email="${escapeHtml(u.email)}" title="Delete Account" style="font-size:0.74rem; margin-left:4px;">🗑️</button>
          </td>
        </tr>
      `;
    }).join('');
  }

  // Wire Super Admin Controls
  const saSwitchBtn = document.getElementById('super-admin-switch-btn');
  if (saSwitchBtn) {
    saSwitchBtn.addEventListener('click', () => {
      const saView = document.getElementById('super-admin-view');
      const mainEl = document.querySelector('main.main-content');
      const vtView = document.getElementById('visit-tracker-view');
      if (vtView) vtView.style.display = 'none';
      if (!saView || !mainEl) return;
      const showingSa = saView.style.display !== 'none';
      if (showingSa) {
        saView.style.display = 'none';
        mainEl.style.display = 'block';
        saSwitchBtn.innerHTML = '<span>👑 Super Admin View</span>';
      } else {
        saView.style.display = 'block';
        mainEl.style.display = 'none';
        saSwitchBtn.innerHTML = '<span>📊 Lead Dashboard</span>';
        loadSuperAdminUsers();
      }
    });
  }

  const saNewRole = document.getElementById('sa-new-role');
  const saSpGroup = document.getElementById('sa-sp-name-group');
  const saOrgGroup = document.getElementById('sa-org-group');
  const saRoleHelper = document.getElementById('sa-role-helper-text');
  if (saNewRole) {
    saNewRole.addEventListener('change', () => {
      const isTeam = saNewRole.value === 'Sales Person';
      if (saSpGroup) saSpGroup.style.display = isTeam ? 'flex' : 'none';
      if (saOrgGroup) saOrgGroup.style.display = isTeam ? 'none' : 'flex';
      if (saRoleHelper) {
        saRoleHelper.textContent = isTeam
          ? 'Team accounts can only view and call their assigned leads and cannot create any account.'
          : 'Admin accounts can manage leads and create Team accounts, but cannot create Super Admin.';
      }
    });
  }

  const saCreateForm = document.getElementById('sa-create-user-form');
  if (saCreateForm) {
    saCreateForm.addEventListener('submit', async (e) => {
      e.preventDefault();
      const role = document.getElementById('sa-new-role')?.value || 'Admin';
      const name = (document.getElementById('sa-new-name')?.value || '').trim();
      const email = (document.getElementById('sa-new-email')?.value || '').trim();
      const password = (document.getElementById('sa-new-password')?.value || '').trim();
      const organisation = (document.getElementById('sa-new-organisation')?.value || '').trim();
      const spName = (document.getElementById('sa-new-sp-name')?.value || '').trim();
      const submitBtn = document.getElementById('sa-create-submit-btn');

      if (submitBtn) submitBtn.disabled = true;
      try {
        const res = await apiFetch('/api/users', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            role,
            name,
            email,
            password,
            organisation: role === 'Admin' ? organisation : '',
            sales_person_name: role === 'Sales Person' ? (spName || name) : 'All'
          })
        });
        const data = await res.json();
        if (!res.ok) {
          showToast(data.error || 'Failed to create access', 'error');
        } else {
          showToast(data.message || 'Access created successfully', 'success');
          saCreateForm.reset();
          if (saSpGroup) saSpGroup.style.display = 'none';
          if (saOrgGroup) saOrgGroup.style.display = 'flex';
          await loadSuperAdminUsers();
          await loadOrganisationsDropdown();
        }
      } catch (err) {
        showToast('Network error creating access', 'error');
      } finally {
        if (submitBtn) submitBtn.disabled = false;
      }
    });
  }

  document.getElementById('sa-refresh-btn')?.addEventListener('click', loadSuperAdminUsers);
  document.getElementById('sa-search-input')?.addEventListener('input', renderSuperAdminUsers);
  document.getElementById('sa-filter-tabs')?.addEventListener('click', (e) => {
    const tab = e.target.closest('.sa-tab');
    if (!tab) return;
    document.querySelectorAll('#sa-filter-tabs .sa-tab').forEach(t => t.classList.remove('active'));
    tab.classList.add('active');
    saActiveFilter = tab.dataset.filter || 'all';
    renderSuperAdminUsers();
  });

  async function loadOrganisationsDropdown() {
    const orgSelect = document.getElementById('filter-organisation');
    if (!orgSelect) return;
    try {
      const res = await apiFetch('/api/organisations');
      if (!res.ok) return;
      const orgs = await res.json();
      const prev = state.organisation || 'all';
      orgSelect.innerHTML = '<option value="all">All Organisations</option>' +
        orgs.map(o => `<option value="${escapeHtml(o)}">${escapeHtml(o)}</option>`).join('');
      orgSelect.value = orgs.includes(prev) ? prev : 'all';
    } catch (e) {
      console.error('Failed to load organisations:', e);
    }
  }

  document.getElementById('filter-organisation')?.addEventListener('change', (e) => {
    state.organisation = e.target.value || 'all';
    state.currentPage = 1;
    fetchLeads();
    fetchStats();
  });

  document.getElementById('sa-users-tbody')?.addEventListener('click', async (e) => {
    const viewOrgBtn = e.target.closest('.sa-view-org-btn');
    if (viewOrgBtn) {
      const org = viewOrgBtn.dataset.org || 'all';
      state.organisation = org;
      const orgSelect = document.getElementById('filter-organisation');
      if (orgSelect) orgSelect.value = org;
      const saView = document.getElementById('super-admin-view');
      const mainEl = document.querySelector('main.main-content');
      const vtView = document.getElementById('visit-tracker-view');
      const switchBtn = document.getElementById('super-admin-switch-btn');
      if (vtView) vtView.style.display = 'none';
      if (saView) saView.style.display = 'none';
      if (mainEl) mainEl.style.display = 'block';
      if (switchBtn) switchBtn.innerHTML = '<span>👑 Super Admin View</span>';
      state.currentPage = 1;
      fetchLeads();
      fetchStats();
      showToast(`Viewing data for Organisation: ${org}`, 'success');
      return;
    }
    const copyBtn = e.target.closest('.sa-copy-btn');
    if (copyBtn) {
      const val = copyBtn.dataset.copy || '';
      if (val && navigator.clipboard) {
        await navigator.clipboard.writeText(val);
        showToast('Copied to clipboard', 'success');
      }
      return;
    }

    const pwdBtn = e.target.closest('.sa-toggle-pwd-btn');
    if (pwdBtn) {
      const span = pwdBtn.parentElement?.querySelector('.sa-pwd-val');
      if (span) {
        const shown = span.dataset.shown === '1';
        span.textContent = shown ? '••••••' : span.dataset.pwd;
        span.dataset.shown = shown ? '0' : '1';
      }
      return;
    }

    const resetBtn = e.target.closest('.sa-reset-pwd-btn');
    if (resetBtn) {
      const id = resetBtn.dataset.id;
      const email = resetBtn.dataset.email;
      const newPwd = prompt(`Enter new password for ${email} (min 4 characters):`);
      if (!newPwd || newPwd.trim().length < 4) {
        if (newPwd !== null) showToast('Password must be at least 4 characters', 'error');
        return;
      }
      const res = await apiFetch(`/api/users/${id}`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ password: newPwd.trim() })
      });
      const data = await res.json();
      if (res.ok) {
        showToast(`Password updated for ${email}`, 'success');
        await loadSuperAdminUsers();
      } else {
        showToast(data.error || 'Password reset failed', 'error');
      }
      return;
    }

    const blockBtn = e.target.closest('.sa-block-btn');
    if (blockBtn) {
      const id = blockBtn.dataset.id;
      const curActive = Number(blockBtn.dataset.active);
      const nextActive = curActive === 0 ? 1 : 0;
      const email = blockBtn.dataset.email;
      const res = await apiFetch(`/api/users/${id}`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ is_active: nextActive })
      });
      const data = await res.json();
      if (res.ok) {
        showToast(`${email} ${nextActive === 0 ? 'blocked' : 'unblocked'}`, 'success');
        await loadSuperAdminUsers();
      } else {
        showToast(data.error || 'Action failed', 'error');
      }
      return;
    }

    const delBtn = e.target.closest('.sa-del-btn');
    if (delBtn) {
      const id = delBtn.dataset.id;
      const email = delBtn.dataset.email;
      if (!confirm(`Delete account ${email}?`)) return;
      const res = await apiFetch(`/api/users/${id}`, { method: 'DELETE' });
      const data = await res.json();
      if (res.ok) {
        showToast(`Deleted ${email}`, 'success');
        await loadSuperAdminUsers();
      } else {
        showToast(data.error || 'Delete failed', 'error');
      }
    }
  });

  // =========================================================================
  // VISIT TRACKER (CALENDAR COLUMN VIEW)
  // =========================================================================
  let vtAllVisits = [];
  let vtStartDate = new Date();
  vtStartDate.setHours(0, 0, 0, 0);
  let vtShowAllDates = false;

  function toIsoDate(d) {
    const y = d.getFullYear();
    const m = String(d.getMonth() + 1).padStart(2, '0');
    const day = String(d.getDate()).padStart(2, '0');
    return `${y}-${m}-${day}`;
  }

  function formatVtColHeader(isoDate) {
    const todayIso = toIsoDate(new Date());
    const d = new Date(isoDate + 'T00:00:00');
    if (isNaN(d.getTime())) return { main: isoDate, sub: '' };
    const main = d.toLocaleDateString('en-GB', { day: '2-digit', month: 'short', year: 'numeric' });
    const weekday = d.toLocaleDateString('en-US', { weekday: 'short' });
    const sub = isoDate === todayIso ? `${weekday} • Today` : weekday;
    return { main, sub, isToday: isoDate === todayIso };
  }

  async function loadVisitTracker() {
    const board = document.getElementById('vt-columns-board');
    if (!board) return;
    board.innerHTML = '<div style="padding:2rem; color:var(--text-muted);">Loading scheduled visits...</div>';
    try {
      const params = new URLSearchParams();
      if (state.organisation && state.organisation !== 'all') {
        params.append('organisation', state.organisation);
      }
      const qs = params.toString();
      const res = await apiFetch(qs ? `/api/visits?${qs}` : '/api/visits');
      if (!res.ok) throw new Error('Failed to load visits');
      const data = await res.json();
      vtAllVisits = data.visits || [];
      renderVisitTracker();
    } catch (err) {
      console.error('Visit Tracker error:', err);
      board.innerHTML = '<div style="padding:2rem; color:#dc2626;">Failed to load visits.</div>';
    }
  }

  function renderVisitTracker() {
    const board = document.getElementById('vt-columns-board');
    if (!board) return;
    const q = (document.getElementById('vt-search-input')?.value || '').trim().toLowerCase();
    const filtered = vtAllVisits.filter(v => {
      if (!q) return true;
      const hay = `${v.full_name || ''} ${v.phone_number || ''} ${v.sales_person || ''} ${v.lead_stage || ''} ${v.city || ''}`.toLowerCase();
      return hay.includes(q);
    });

    const byDate = {};
    filtered.forEach(v => {
      const dKey = v.visit_date || toIsoDate(new Date());
      if (!byDate[dKey]) byDate[dKey] = [];
      byDate[dKey].push(v);
    });

    let datesToRender = [];
    if (vtShowAllDates) {
      datesToRender = Object.keys(byDate).sort();
      if (!datesToRender.length) datesToRender = [toIsoDate(new Date())];
    } else {
      for (let i = 0; i < 7; i++) {
        const d = new Date(vtStartDate);
        d.setDate(d.getDate() + i);
        datesToRender.push(toIsoDate(d));
      }
    }

    board.innerHTML = datesToRender.map(iso => {
      const hdr = formatVtColHeader(iso);
      const list = byDate[iso] || [];
      const cardsHtml = list.length ? list.map(v => {
        const isDone = (v.lead_stage || '').toLowerCase() === 'visit done';
        const stageCls = isDone ? 'stage-done' : 'stage-schedule';
        const bannerText = isDone ? 'VISIT DONE' : 'VISIT SCHEDULE';
        const spName = (v.sales_person && v.sales_person.toLowerCase() !== 'unassigned') ? v.sales_person : 'Unassigned';
        const spInit = spName.split(/\s+/).filter(Boolean).slice(0, 2).map(w => w[0].toUpperCase()).join('') || 'U';
        const shortDate = hdr.main.replace(/\s+\d{4}$/, '');

        return `
          <div class="vt-visit-card" data-lead-id="${escapeHtml(v.id)}" title="Click to view all customer details">
            <div class="vt-card-banner ${stageCls}">${bannerText}</div>
            <div class="vt-card-body">
              <h4 class="vt-client-name">${escapeHtml(v.full_name || 'Unknown Client')}</h4>
              <div class="vt-client-phone">📞 ${escapeHtml((v.phone_number || '').replace(/^p:/, ''))}</div>
              <div class="vt-card-mid">
                <span class="vt-booked-by">
                  <span class="vt-sp-avatar">${escapeHtml(spInit)}</span>
                  <span>${escapeHtml(spName)}</span>
                </span>
                <span class="vt-status-pill ${stageCls}">${escapeHtml(v.lead_stage || 'Visit Schedule')}</span>
              </div>
              <div class="vt-card-footer">
                <span>🕒 ${escapeHtml(v.visit_time || 'Time TBD')}</span>
                <span>📅 ${escapeHtml(shortDate)}</span>
              </div>
            </div>
          </div>
        `;
      }).join('') : '<div class="vt-empty-col">No visits scheduled</div>';

      return `
        <div class="vt-date-col ${hdr.isToday ? 'is-today' : ''}">
          <div class="vt-col-header">
            <div>
              <div class="vt-col-date-main">${escapeHtml(hdr.main)}</div>
              <div class="vt-col-date-sub">${escapeHtml(hdr.sub)}</div>
            </div>
            <span class="vt-col-count">${list.length} ${list.length === 1 ? 'visit' : 'visits'}</span>
          </div>
          <div class="vt-col-cards">${cardsHtml}</div>
        </div>
      `;
    }).join('');
  }

  document.getElementById('visit-tracker-btn')?.addEventListener('click', () => {
    const vtView = document.getElementById('visit-tracker-view');
    const saView = document.getElementById('super-admin-view');
    const mainEl = document.querySelector('main.main-content');
    if (saView) saView.style.display = 'none';
    if (mainEl) mainEl.style.display = 'none';
    if (vtView) vtView.style.display = 'block';
    loadVisitTracker();
  });

  document.getElementById('vt-back-leads-btn')?.addEventListener('click', () => {
    const vtView = document.getElementById('visit-tracker-view');
    const mainEl = document.querySelector('main.main-content');
    if (vtView) vtView.style.display = 'none';
    if (mainEl) mainEl.style.display = 'block';
    const saSwitchBtn = document.getElementById('super-admin-switch-btn');
    if (saSwitchBtn && saSwitchBtn.style.display !== 'none') {
      saSwitchBtn.innerHTML = '<span>👑 Super Admin View</span>';
    }
  });

  document.getElementById('vt-prev-week-btn')?.addEventListener('click', () => {
    vtShowAllDates = false;
    document.getElementById('vt-all-dates-btn')?.classList.remove('btn-primary');
    vtStartDate.setDate(vtStartDate.getDate() - 7);
    renderVisitTracker();
  });

  document.getElementById('vt-next-week-btn')?.addEventListener('click', () => {
    vtShowAllDates = false;
    document.getElementById('vt-all-dates-btn')?.classList.remove('btn-primary');
    vtStartDate.setDate(vtStartDate.getDate() + 7);
    renderVisitTracker();
  });

  document.getElementById('vt-today-btn')?.addEventListener('click', () => {
    vtShowAllDates = false;
    document.getElementById('vt-all-dates-btn')?.classList.remove('btn-primary');
    vtStartDate = new Date();
    vtStartDate.setHours(0, 0, 0, 0);
    renderVisitTracker();
  });

  document.getElementById('vt-all-dates-btn')?.addEventListener('click', (e) => {
    vtShowAllDates = !vtShowAllDates;
    e.currentTarget.classList.toggle('btn-primary', vtShowAllDates);
    renderVisitTracker();
  });

  document.getElementById('vt-search-input')?.addEventListener('input', renderVisitTracker);

  document.getElementById('vt-columns-board')?.addEventListener('click', (e) => {
    const card = e.target.closest('.vt-visit-card');
    if (!card) return;
    const leadId = card.dataset.leadId;
    if (leadId) {
      openLeadModal(leadId, false);
    }
  });

  document.getElementById('btn-apply-search')?.addEventListener('click', () => {
    const inp = document.getElementById('global-search');
    state.search = inp ? inp.value.trim() : '';
    state.currentPage = 1;
    fetchLeads();
    fetchStats();
  });

  document.getElementById('global-search')?.addEventListener('keydown', (e) => {
    if (e.key === 'Enter') {
      e.preventDefault();
      state.search = e.currentTarget.value.trim();
      state.currentPage = 1;
      fetchLeads();
      fetchStats();
    }
  });

  checkAuthAndInit();
});
