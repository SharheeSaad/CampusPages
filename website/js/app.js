/**
 * CampusPages - Application Logic & Live Backend Controller
 * Fully wired to Flask + MySQL REST endpoints across Student, Faculty, and Admin views.
 * - Red Theme (UCSI Crimson) + Persistent Dark/Light Mode
 * - Separate Authenticated Views (/login -> / for Student & Faculty, /admin for Owner)
 * - Direct MySQL Persistence (No stale localStorage data overrides)
 */

const store = window.CampusPagesStore;

function getState() {
  return store.get();
}

function saveState() {
  store.save();
}

async function refreshFromServer() {
  await store.refresh();
}

// =====================================================================
// Dark Mode Management (UI preference only)
// =====================================================================
function applyTheme(theme) {
  const html = document.documentElement;
  const iconMoon = document.getElementById('themeIconMoon');
  const iconSun = document.getElementById('themeIconSun');

  if (theme === 'dark') {
    html.classList.add('dark');
    localStorage.setItem('campuspages_theme', 'dark');
    if (iconMoon) iconMoon.classList.add('hidden');
    if (iconSun) iconSun.classList.remove('hidden');
  } else {
    html.classList.remove('dark');
    localStorage.setItem('campuspages_theme', 'light');
    if (iconMoon) iconMoon.classList.remove('hidden');
    if (iconSun) iconSun.classList.add('hidden');
  }
}

function toggleDarkMode() {
  const currentTheme = document.documentElement.classList.contains('dark') ? 'dark' : 'light';
  const newTheme = currentTheme === 'dark' ? 'light' : 'dark';
  applyTheme(newTheme);
  showToast(
    newTheme === 'dark' ? 'Dark Mode Enabled' : 'Light Mode Enabled',
    `Interface appearance updated to ${newTheme} theme.`
  );
}

// =====================================================================
// Fallback Procedural SVG QR Code Matrix Generator
// =====================================================================
function generateQRCodeSVG(token, size = 180) {
  let hash = 0;
  for (let i = 0; i < token.length; i++) {
    hash = (hash << 5) - hash + token.charCodeAt(i);
    hash |= 0;
  }

  const gridSize = 25;
  const cellSize = 100 / gridSize;
  const matrix = Array.from({ length: gridSize }, () => Array(gridSize).fill(0));

  const drawFinder = (startX, startY) => {
    for (let r = 0; r < 7; r++) {
      for (let c = 0; c < 7; c++) {
        if (
          r === 0 || r === 6 || c === 0 || c === 6 ||
          (r >= 2 && r <= 4 && c >= 2 && c <= 4)
        ) {
          matrix[startY + r][startX + c] = 1;
        } else {
          matrix[startY + r][startX + c] = 0;
        }
      }
    }
  };

  drawFinder(1, 1);
  drawFinder(gridSize - 8, 1);
  drawFinder(1, gridSize - 8);

  for (let i = 8; i < gridSize - 8; i++) {
    matrix[7][i] = i % 2 === 0 ? 1 : 0;
    matrix[i][7] = i % 2 === 0 ? 1 : 0;
  }

  let prng = Math.abs(hash) + 12345;
  for (let r = 0; r < gridSize; r++) {
    for (let c = 0; c < gridSize; c++) {
      const inTopLeft = r <= 8 && c <= 8;
      const inTopRight = r <= 8 && c >= gridSize - 9;
      const inBottomLeft = r >= gridSize - 9 && c <= 8;
      const isTiming = r === 7 || c === 7;

      if (!inTopLeft && !inTopRight && !inBottomLeft && !isTiming) {
        prng = (prng * 9301 + 49297) % 233280;
        const rand = prng / 233280;
        matrix[r][c] = rand > 0.52 ? 1 : 0;
      }
    }
  }

  let rects = '';
  for (let r = 0; r < gridSize; r++) {
    for (let c = 0; c < gridSize; c++) {
      if (matrix[r][c] === 1) {
        const x = (c * cellSize).toFixed(2);
        const y = (r * cellSize).toFixed(2);
        const w = (cellSize + 0.1).toFixed(2);
        const h = (cellSize + 0.1).toFixed(2);
        const fill =
          (r < 7 && c < 7) || (r < 7 && c >= gridSize - 7) || (r >= gridSize - 7 && c < 7)
            ? '#0f172a'
            : '#dc2626';
        rects += `<rect x="${x}" y="${y}" width="${w}" height="${h}" fill="${fill}" />`;
      }
    }
  }

  return `
    <svg class="w-full h-full max-w-[${size}px] max-h-[${size}px] mx-auto" viewBox="0 0 100 100" fill="none" xmlns="http://www.w3.org/2000/svg">
      <rect width="100" height="100" fill="white" rx="4" />
      ${rects}
    </svg>
  `;
}

// =====================================================================
// Student View: Dynamic Program Select, Semester Pills & Course Search
// =====================================================================
function renderProgramSelect() {
  const state = getState();
  const select = document.getElementById('studentProgrammeSelect');
  if (!select) return;

  const currentVal = parseInt(select.value, 10) || state.activeProgrammeId || 1;
  select.innerHTML = '';

  state.programmes.forEach((prog) => {
    const opt = document.createElement('option');
    opt.value = prog.id;
    opt.innerText = `${prog.name} (${prog.code})`;
    if (prog.id === currentVal) opt.selected = true;
    select.appendChild(opt);
  });
}

function renderSemesterPills() {
  const state = getState();
  const container = document.getElementById('semesterPillsContainer');
  if (!container) return;

  const total = state.totalSemesters || 9;
  const active = state.activeSemester;

  let html = `
    <button onclick="filterSemester('all')" id="sem-pill-all" 
            class="px-2.5 py-1 rounded-lg transition-all text-xs ${
              active === 'all'
                ? 'font-bold bg-white dark:bg-slate-700 text-red-700 dark:text-red-300 shadow-sm'
                : 'font-medium text-slate-600 dark:text-slate-400 hover:text-slate-900 dark:hover:text-white'
            }">
      All
    </button>
  `;

  for (let s = 1; s <= total; s++) {
    const isActive = active === s;
    const isCurrent = s === 4;
    html += `
      <button onclick="filterSemester(${s})" id="sem-pill-${s}" 
              class="px-2.5 py-1 rounded-lg transition-all text-xs ${
                isActive
                  ? 'font-bold bg-white dark:bg-slate-700 text-red-700 dark:text-red-300 shadow-sm'
                  : 'font-medium text-slate-600 dark:text-slate-400 hover:text-slate-900 dark:hover:text-white'
              }">
        Sem ${s}${isCurrent ? ' (Current)' : ''}
      </button>
    `;
  }

  container.innerHTML = html;
}

function filterSemester(sem) {
  const state = getState();
  state.activeSemester = sem;
  renderSemesterPills();
  renderStudentCatalog();
  renderBundleHero();
}

function handleProgrammeChange() {
  const select = document.getElementById('studentProgrammeSelect');
  if (!select) return;
  const state = getState();
  state.activeProgrammeId = parseInt(select.value, 10);
  renderStudentCatalog();
  renderBundleHero();
}

function handleCourseFilterSearch() {
  const input = document.getElementById('courseFilterSearch');
  const clearBtn = document.getElementById('clearCourseFilterBtn');
  if (input && clearBtn) {
    if (input.value.trim().length > 0) {
      clearBtn.classList.remove('hidden');
    } else {
      clearBtn.classList.add('hidden');
    }
  }
  renderStudentCatalog();
}

function clearCourseFilterSearch() {
  const input = document.getElementById('courseFilterSearch');
  const clearBtn = document.getElementById('clearCourseFilterBtn');
  if (input) input.value = '';
  if (clearBtn) clearBtn.classList.add('hidden');
  renderStudentCatalog();
}

function renderCourseSearchDatalist() {
  const state = getState();
  const datalist = document.getElementById('courseSearchDatalist');
  if (!datalist) return;

  datalist.innerHTML = '';
  const seenCodes = new Set();
  state.books.forEach((b) => {
    if (!seenCodes.has(b.courseCode)) {
      seenCodes.add(b.courseCode);
      const opt = document.createElement('option');
      opt.value = b.courseCode;
      opt.label = `${b.courseCode} - ${b.courseTitle}`;
      datalist.appendChild(opt);
    }
  });

  state.courses.forEach((c) => {
    if (!seenCodes.has(c.code)) {
      seenCodes.add(c.code);
      const opt = document.createElement('option');
      opt.value = c.code;
      opt.label = `${c.code} - ${c.title}`;
      datalist.appendChild(opt);
    }
  });
}

function renderSellBookSelect() {
  const state = getState();
  const select = document.getElementById('sellCourse');
  if (!select) return;

  select.innerHTML = '';
  state.books.forEach((b) => {
    const opt = document.createElement('option');
    opt.value = b.id;
    opt.innerText = `${b.courseCode} - ${b.title} (Sem ${b.semester})`;
    select.appendChild(opt);
  });
}

function renderBundleHero() {
  const state = getState();
  const progSelect = document.getElementById('studentProgrammeSelect');
  const progId = progSelect ? parseInt(progSelect.value, 10) : state.activeProgrammeId || 1;
  const prog = state.programmes.find((p) => p.id === progId) || state.programmes[0] || { code: 'BCS', name: 'Computer Science' };
  const sem = state.activeSemester === 'all' ? 4 : state.activeSemester;

  const bundleTitle = document.getElementById('bundleHeroTitle');
  const bundleModules = document.getElementById('bundleHeroModules');
  const bundlePrice = document.getElementById('bundleHeroPrice');
  const bundleBtn = document.getElementById('bundleHeroReserveBtn');

  const semesterBooks = state.books.filter(
    (b) => b.programmeId === prog.id && (b.semester === sem || state.activeSemester === 'all')
  );

  const totalBundlePrice = semesterBooks.reduce((sum, b) => sum + b.newPrice, 0);

  if (bundleTitle) bundleTitle.innerText = `${prog.code} Semester ${sem} Course Bundle`;
  if (bundleModules) bundleModules.innerText = `${semesterBooks.length} Required ${semesterBooks.length === 1 ? 'Course' : 'Courses'}`;
  if (bundlePrice) bundlePrice.innerText = `BDT ${totalBundlePrice.toLocaleString()}`;
  if (bundleBtn) {
    bundleBtn.disabled = semesterBooks.length === 0;
    bundleBtn.title = semesterBooks.length === 0 ? 'No courses in this semester' : 'Reserve complete bundle';
  }
}

function renderStudentCatalog() {
  const state = getState();
  const grid = document.getElementById('studentBookGrid');
  const searchInput = document.getElementById('globalSearch');
  const courseFilterSearch = document.getElementById('courseFilterSearch');
  const progSelect = document.getElementById('studentProgrammeSelect');

  if (!grid) return;
  grid.innerHTML = '';

  const query = searchInput ? searchInput.value.trim().toLowerCase() : '';
  const courseQuery = courseFilterSearch ? courseFilterSearch.value.trim().toLowerCase() : '';
  const progId = progSelect ? parseInt(progSelect.value, 10) : state.activeProgrammeId || 1;
  const activeSem = state.activeSemester;

  const filteredBooks = state.books.filter((b) => {
    const matchCourse =
      !courseQuery ||
      b.courseCode.toLowerCase().includes(courseQuery) ||
      b.courseTitle.toLowerCase().includes(courseQuery) ||
      b.title.toLowerCase().includes(courseQuery);

    const matchProg = !courseQuery
      ? (b.programmeId === progId)
      : (b.programmeId === progId || b.courseCode.toLowerCase().includes(courseQuery));

    const matchSem = !courseQuery ? (activeSem === 'all' || b.semester === activeSem) : true;

    const matchGlobal =
      !query ||
      b.title.toLowerCase().includes(query) ||
      b.author.toLowerCase().includes(query) ||
      b.courseCode.toLowerCase().includes(query) ||
      b.courseTitle.toLowerCase().includes(query) ||
      (b.isbn || '').toLowerCase().includes(query);

    return matchCourse && matchProg && matchSem && matchGlobal;
  });

  const countBadge = document.getElementById('catalogBookCount');
  if (countBadge) {
    if (courseQuery) {
      countBadge.innerHTML = `Showing <strong>${filteredBooks.length}</strong> book${filteredBooks.length === 1 ? '' : 's'} for course "<strong>${courseFilterSearch.value.trim()}</strong>"`;
    } else {
      countBadge.innerText = `Showing ${filteredBooks.length} syllabus ${filteredBooks.length === 1 ? 'title' : 'titles'}`;
    }
  }

  if (filteredBooks.length === 0) {
    grid.innerHTML = `
      <div class="col-span-full py-16 text-center bg-white dark:bg-slate-800 rounded-3xl border border-dashed border-slate-300 dark:border-slate-700 p-8 space-y-3">
        <div class="w-12 h-12 rounded-2xl bg-red-50 dark:bg-red-900/30 text-red-600 dark:text-red-400 flex items-center justify-center mx-auto text-xl font-bold">
          <svg class="w-6 h-6" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M12 6.253v13m0-13C10.832 5.477 9.246 5 7.5 5S4.168 5.477 3 6.253v13C4.168 18.477 5.754 18 7.5 18s3.332.477 4.5 1.253m0-13C13.168 5.477 14.754 5 16.5 5c1.747 0 3.332.477 4.5 1.253v13C19.832 18.477 18.247 18 16.5 18c-1.746 0-3.332.477-4.5 1.253"/></svg>
        </div>
        <h4 class="font-bold text-slate-800 dark:text-white text-base">No Books Found for this Course</h4>
        <p class="text-xs text-slate-500 dark:text-slate-400 max-w-md mx-auto">
          ${courseQuery ? `No textbook registered under course code or name matching "<strong>${courseFilterSearch.value.trim()}</strong>".` : 'No course books match the selected program or search filter. Try choosing "All" or another semester.'}
        </p>
        <button onclick="resetFilters()" class="px-4 py-2 bg-red-50 dark:bg-slate-700 hover:bg-red-100 dark:hover:bg-slate-600 text-red-700 dark:text-red-300 font-bold text-xs rounded-xl transition-all">Clear Filters & Show All</button>
      </div>
    `;
    return;
  }

  filteredBooks.forEach((book) => {
    const availableStock = Math.max(0, book.qtyNew - book.qtyReserved);
    const isOutOfStock = availableStock <= 0;

    const usedListing = state.usedListings.find(
      (ul) => ul.bookId === book.id && ul.status === 'available'
    );

    const card = document.createElement('div');
    card.className =
      'book-card bg-white dark:bg-slate-800/95 rounded-2xl border border-slate-200 dark:border-slate-700 shadow-sm flex flex-col justify-between p-5 space-y-4';

    card.innerHTML = `
      <div class="space-y-3">
        <div class="flex items-center justify-between text-xs">
          <div class="flex items-center gap-2">
            <span class="font-mono font-bold px-2 py-0.5 bg-slate-100 dark:bg-slate-700 text-slate-800 dark:text-slate-200 rounded-md border border-slate-200 dark:border-slate-600">${book.courseCode}</span>
            <span class="text-[10px] font-semibold text-slate-400 dark:text-slate-500">Sem ${book.semester}</span>
          </div>
          ${
            isOutOfStock
              ? '<span class="px-2 py-0.5 rounded-full text-[10px] font-extrabold bg-red-100 dark:bg-red-950/50 text-red-700 dark:text-red-400 border border-red-200 dark:border-red-800">Out of Stock</span>'
              : availableStock <= 3
              ? `<span class="px-2 py-0.5 rounded-full text-[10px] font-extrabold bg-amber-100 dark:bg-amber-950/50 text-amber-800 dark:text-amber-300 border border-amber-200 dark:border-amber-800">Only ${availableStock} Left</span>`
              : `<span class="px-2 py-0.5 rounded-full text-[10px] font-extrabold bg-emerald-100 dark:bg-emerald-950/50 text-emerald-800 dark:text-emerald-300 border border-emerald-200 dark:border-emerald-800">${availableStock} Available</span>`
          }
        </div>

        <div>
          <h4 class="font-bold text-slate-900 dark:text-white text-sm leading-snug line-clamp-2">${book.title}</h4>
          <p class="text-xs text-slate-500 dark:text-slate-400 mt-0.5">${book.author} &bull; <span class="text-red-600 dark:text-red-400 font-semibold">${book.edition}</span></p>
          <div class="flex items-center gap-2 mt-1">
            <span class="text-[10px] font-mono text-slate-400 dark:text-slate-500">ISBN: ${book.isbn || 'N/A'}</span>
            <span class="text-[10px] text-emerald-700 dark:text-emerald-400 bg-emerald-50 dark:bg-emerald-950/40 px-1.5 py-0.2 rounded font-medium">&check; Syllabus Mandated</span>
          </div>
        </div>

        <div class="pt-2 space-y-2">
          <div class="flex items-center justify-between p-2.5 rounded-xl border ${
            isOutOfStock
              ? 'bg-slate-50 dark:bg-slate-800/50 border-slate-200 dark:border-slate-700 opacity-60'
              : 'bg-red-50/40 dark:bg-red-950/30 border-red-100 dark:border-red-900/50'
          }">
            <div class="flex items-center gap-2">
              <input type="radio" name="opt_book_${book.id}" id="opt_new_${book.id}" value="new" ${
      isOutOfStock ? 'disabled' : 'checked'
    } class="text-red-600 focus:ring-red-500 accent-red-600">
              <label for="opt_new_${book.id}" class="text-xs cursor-pointer">
                <span class="font-bold text-slate-800 dark:text-slate-200 block">Brand New Copy</span>
                <span class="text-[10px] text-slate-500 dark:text-slate-400">${
                  isOutOfStock ? 'Wholesale backorder' : availableStock + ' shelf units available'
                }</span>
              </label>
            </div>
            <div class="text-right">
              <span class="text-xs font-black text-slate-900 dark:text-white block">BDT ${book.newPrice.toLocaleString()}</span>
              <span class="text-[9px] text-slate-400">Official Retail</span>
            </div>
          </div>

          ${
            usedListing
              ? `
              <div class="flex items-center justify-between p-2.5 rounded-xl border bg-emerald-50/70 dark:bg-emerald-950/40 border-emerald-200 dark:border-emerald-800">
                <div class="flex items-center gap-2">
                  <input type="radio" name="opt_book_${book.id}" id="opt_used_${book.id}" value="used_${usedListing.id}" ${isOutOfStock ? 'checked' : ''} class="text-emerald-600 focus:ring-emerald-500 accent-emerald-600">
                  <label for="opt_used_${book.id}" class="text-xs cursor-pointer">
                    <span class="font-bold text-emerald-950 dark:text-emerald-200 flex items-center gap-1.5">
                      Senior Resale (P2P)
                      <span class="px-1.5 py-0.2 bg-emerald-200 dark:bg-emerald-800 text-emerald-900 dark:text-emerald-100 rounded text-[9px] uppercase font-extrabold tracking-wider">${usedListing.conditionGrade}</span>
                    </span>
                    <span class="text-[10px] text-emerald-700 dark:text-emerald-400 block">Verified by campus counter</span>
                  </label>
                </div>
                <div class="text-right">
                  <span class="text-xs font-black text-emerald-700 dark:text-emerald-300 block">BDT ${usedListing.approvedPrice.toLocaleString()}</span>
                  <span class="text-[9px] text-emerald-600 dark:text-emerald-400 font-semibold">Save ${(
                    ((book.newPrice - usedListing.approvedPrice) / book.newPrice) *
                    100
                  ).toFixed(0)}%</span>
                </div>
              </div>
            `
              : `
              <div class="flex items-center justify-between p-2.5 rounded-xl bg-slate-50 dark:bg-slate-700/40 border border-slate-100 dark:border-slate-700 text-slate-400 text-xs">
                <div>
                  <span class="font-semibold block text-[11px] text-slate-600 dark:text-slate-400">Senior Resale (P2P)</span>
                  <span class="text-[10px]">No used copies verified currently</span>
                </div>
                <button onclick="openModal('modalSellBook')" class="text-[10px] text-red-600 dark:text-red-400 font-bold hover:underline">
                  Have one? Sell it
                </button>
              </div>
            `
          }
        </div>
      </div>

      <div class="pt-3 border-t border-slate-100 dark:border-slate-700">
        ${
          isOutOfStock && !usedListing
            ? `
            <button onclick="openWaitlistModal(${book.id})" 
                    class="w-full py-2.5 px-3 bg-amber-500 hover:bg-amber-600 text-white font-bold text-xs rounded-xl shadow-sm transition-all flex items-center justify-center gap-1.5">
              <svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M15 17h5l-1.405-1.405A2.032 2.032 0 0118 14.158V11a6.002 6.002 0 00-4-5.659V5a2 2 0 10-4 0v.341C7.67 6.165 6 8.388 6 11v3.159c0 .538-.214 1.055-.595 1.436L4 17h5m6 0v1a3 3 0 11-6 0v-1m6 0H9"/></svg>
              <span>Join Restock Waitlist</span>
            </button>
          `
            : `
            <button onclick="openReserveModal(${book.id})" 
                    class="w-full py-2.5 px-3 bg-red-600 hover:bg-red-700 text-white font-bold text-xs rounded-xl shadow-sm shadow-red-600/20 transition-all flex items-center justify-center gap-1.5">
              <svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M16 11V7a4 4 0 00-8 0v4M5 9h14l1 12H4L5 9z"/></svg>
              <span>Reserve Copy for Pickup</span>
            </button>
          `
        }
      </div>
    `;

    grid.appendChild(card);
  });
}

function resetFilters() {
  const searchInput = document.getElementById('globalSearch');
  if (searchInput) searchInput.value = '';
  clearCourseFilterSearch();
  filterSemester('all');
}

// =====================================================================
// Reservation Modal & Checkout Engine (FR-03, FR-06, FR-07, FR-08)
// =====================================================================
let activeReserveConfig = null;

function openReserveModal(bookId) {
  const state = getState();
  const book = state.books.find((b) => b.id === bookId);
  if (!book) return;

  const selectedRadio = document.querySelector(`input[name="opt_book_${book.id}"]:checked`);
  let isUsed = false;
  let usedListing = null;

  if (selectedRadio && selectedRadio.value.startsWith('used_')) {
    const listingId = parseInt(selectedRadio.value.replace('used_', ''), 10);
    usedListing = state.usedListings.find((ul) => ul.id === listingId);
    isUsed = !!usedListing;
  }

  const price = isUsed ? usedListing.approvedPrice : book.newPrice;

  activeReserveConfig = {
    bookId: book.id,
    isUsed: isUsed,
    usedListingId: usedListing ? usedListing.id : null,
    title: book.title,
    edition: book.edition,
    courseCode: book.courseCode,
    price: price
  };

  document.getElementById('checkoutBookTitle').innerText = book.title;
  document.getElementById('checkoutBookMeta').innerText = `${book.courseCode} • ${book.edition} • ${
    isUsed ? `Used (${usedListing.conditionGrade})` : 'Brand New Copy'
  }`;
  document.getElementById('checkoutPriceDisplay').innerText = `BDT ${price.toLocaleString()}`;

  openModal('modalCheckout');
}

async function confirmCheckout() {
  if (!activeReserveConfig) return;
  const paymentMethod = document.querySelector('input[name="checkout_payment"]:checked').value;

  try {
    const res = await fetch('/api/book/reserve', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        edition_id: activeReserveConfig.bookId,
        is_used: activeReserveConfig.isUsed,
        listing_id: activeReserveConfig.usedListingId,
        payment_method: paymentMethod
      })
    });
    const data = await res.json();
    if (!res.ok || !data.success) {
      showToast('Reservation Failed', data.error || 'Could not complete reservation.');
      return;
    }

    await refreshFromServer();
    closeModal('modalCheckout');
    renderStudentCatalog();
    renderNotifications();

    const freshRes = getState().reservations.find((r) => r.numericId === data.reservation.numericId) || {
      ...data.reservation,
      items: [{
        title: activeReserveConfig.title,
        isUsed: activeReserveConfig.isUsed,
        price: activeReserveConfig.price
      }]
    };
    freshRes.qrSvg = data.reservation.qrSvg;

    displayPickupPass(freshRes);
    showToast('Reservation Saved!', `Slip ${freshRes.id} persisted to MySQL.`);
  } catch (err) {
    showToast('Network Error', 'Failed to reach server for reservation.');
  }
}

async function reserveBundle() {
  const state = getState();
  const progSelect = document.getElementById('studentProgrammeSelect');
  const progId = progSelect ? parseInt(progSelect.value, 10) : state.activeProgrammeId || 1;
  const sem = state.activeSemester === 'all' ? 4 : state.activeSemester;

  try {
    const res = await fetch('/api/bundle/reserve', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        programme_id: progId,
        semester: sem,
        payment_method: 'cash'
      })
    });
    const data = await res.json();
    if (!res.ok || !data.success) {
      showToast('Bundle Unavailable', data.error || 'Could not reserve semester bundle.');
      return;
    }

    await refreshFromServer();
    renderStudentCatalog();
    renderBundleHero();
    renderNotifications();

    const freshRes = getState().reservations.find((r) => r.numericId === data.reservation.numericId) || data.reservation;
    freshRes.qrSvg = data.reservation.qrSvg;

    displayPickupPass(freshRes);
    showToast('Semester Bundle Reserved!', `Order ${freshRes.id} saved to MySQL.`);
  } catch (err) {
    showToast('Network Error', 'Failed to connect to reservation server.');
  }
}

function displayPickupPass(res) {
  const qrContainer = document.getElementById('pickupModalQrCode');
  const tokenDisplay = document.getElementById('pickupModalToken');
  const studentMeta = document.getElementById('pickupModalStudent');
  const itemsContainer = document.getElementById('pickupModalItems');
  const totalDisplay = document.getElementById('pickupModalTotal');
  const statusBadge = document.getElementById('pickupModalStatusBadge');
  const resCodeDisplay = document.getElementById('pickupModalResCode');

  if (resCodeDisplay) resCodeDisplay.innerText = res.id;
  if (tokenDisplay) tokenDisplay.innerText = res.qrToken;
  if (studentMeta) studentMeta.innerText = `Holder: ${res.studentName || 'Student'} (${res.studentId || ''})`;

  if (statusBadge) {
    if (res.status === 'paid_reserved') {
      statusBadge.className = 'inline-block px-3 py-1 bg-emerald-100 dark:bg-emerald-950/60 text-emerald-800 dark:text-emerald-300 text-xs font-bold rounded-full border border-emerald-200 dark:border-emerald-700';
      statusBadge.innerText = `Prepaid via ${res.paymentMethod.toUpperCase()}`;
    } else if (res.status === 'completed' || res.status === 'fulfilled') {
      statusBadge.className = 'inline-block px-3 py-1 bg-red-100 dark:bg-red-950/60 text-red-800 dark:text-red-300 text-xs font-bold rounded-full border border-red-200 dark:border-red-700';
      statusBadge.innerText = 'Completed & Collected';
    } else if (res.status === 'cancelled') {
      statusBadge.className = 'inline-block px-3 py-1 bg-slate-200 dark:bg-slate-700 text-slate-700 dark:text-slate-300 text-xs font-bold rounded-full';
      statusBadge.innerText = 'Cancelled';
    } else {
      statusBadge.className = 'inline-block px-3 py-1 bg-amber-100 dark:bg-amber-950/60 text-amber-800 dark:text-amber-300 text-xs font-bold rounded-full border border-amber-200 dark:border-amber-700';
      statusBadge.innerText = 'Payment Due at Counter (Cash)';
    }
  }

  if (qrContainer) {
    qrContainer.innerHTML = res.qrSvg || generateQRCodeSVG(res.qrToken, 190);
  }

  if (itemsContainer && res.items) {
    itemsContainer.innerHTML = res.items
      .map(
        (item) => `
        <div class="flex justify-between items-center text-xs py-1">
          <span class="font-medium text-slate-700 dark:text-slate-200 truncate max-w-[210px]">${item.title} <span class="text-[10px] text-slate-400">(${item.isUsed ? 'Used' : 'New'})</span></span>
          <span class="font-bold text-slate-900 dark:text-white">BDT ${item.price.toLocaleString()}</span>
        </div>
      `
      )
      .join('');
  }

  if (totalDisplay) {
    totalDisplay.innerText = `BDT ${Number(res.totalAmount || 0).toLocaleString()}.00`;
  }

  openModal('modalPickupPass');
}

function printCurrentPass() {
  window.print();
}

// =====================================================================
// Student View: "My QR Slips" Overview Modal & Cancellation (FR-08, FR-09)
// =====================================================================
function openMySlipsModal() {
  const state = getState();
  const listContainer = document.getElementById('mySlipsList');
  if (!listContainer) return;

  listContainer.innerHTML = '';

  if (state.reservations.length === 0) {
    listContainer.innerHTML = `
      <div class="text-center py-10 text-slate-400 text-xs italic">
        You do not have any active or past pickup slips.
      </div>
    `;
    openModal('modalMySlips');
    return;
  }

  state.reservations.forEach((res) => {
    const isPaid = res.status === 'paid_reserved';
    const isCompleted = res.status === 'completed' || res.status === 'fulfilled';
    const isCancelled = res.status === 'cancelled';

    const card = document.createElement('div');
    card.className =
      'p-4 bg-slate-50 dark:bg-slate-700/40 border border-slate-200 dark:border-slate-700 rounded-2xl flex flex-col sm:flex-row sm:items-center justify-between gap-3 hover:bg-white dark:hover:bg-slate-700 transition-all';

    card.innerHTML = `
      <div class="space-y-1">
        <div class="flex items-center gap-2 flex-wrap">
          <span class="font-mono font-bold text-slate-900 dark:text-white text-xs">${res.id}</span>
          ${
            isCancelled
              ? '<span class="px-2 py-0.5 rounded-full text-[10px] font-bold bg-slate-200 dark:bg-slate-600 text-slate-700 dark:text-slate-200">Cancelled</span>'
              : isCompleted
              ? '<span class="px-2 py-0.5 rounded-full text-[10px] font-bold bg-red-100 dark:bg-red-900/60 text-red-800 dark:text-red-200">Completed</span>'
              : isPaid
              ? '<span class="px-2 py-0.5 rounded-full text-[10px] font-bold bg-emerald-100 dark:bg-emerald-900/60 text-emerald-800 dark:text-emerald-200">Paid (' +
                res.paymentMethod.toUpperCase() +
                ')</span>'
              : '<span class="px-2 py-0.5 rounded-full text-[10px] font-bold bg-amber-100 dark:bg-amber-900/60 text-amber-800 dark:text-amber-200">Due at Counter</span>'
          }
          <span class="text-[10px] text-slate-400">${res.createdAt}</span>
        </div>
        <p class="text-xs text-slate-600 dark:text-slate-300 font-medium">
          ${res.items.map((i) => i.title).join(', ')}
        </p>
        <p class="text-xs font-bold text-slate-900 dark:text-white">Total: BDT ${res.totalAmount.toLocaleString()}</p>
      </div>

      <div class="flex items-center gap-2">
        <button onclick="displayPickupPassById(${res.numericId})" 
                class="px-3 py-1.5 bg-red-600 hover:bg-red-700 text-white font-bold rounded-xl text-xs shadow-sm transition-all flex items-center gap-1.5">
          <svg class="w-3.5 h-3.5" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M12 4v1m6 11h2m-6 0h-2v4m0-11v3m0 0h.01M12 12h4.01M16 20h4M4 12h4m12 0h.01M5 8h2a1 1 0 001-1V5a1 1 0 00-1-1H5a1 1 0 00-1 1v2a1 1 0 001 1zm12 0h2a1 1 0 001-1V5a1 1 0 00-1-1h-2a1 1 0 00-1 1v2a1 1 0 001 1zM5 20h2a1 1 0 001-1v-2a1 1 0 00-1-1H5a1 1 0 00-1 1v2a1 1 0 001 1z"/></svg>
          <span>View QR</span>
        </button>
        ${
          !isCompleted && !isCancelled
            ? `
          <button onclick="cancelReservation(${res.numericId}, '${res.id}')" class="px-2.5 py-1.5 text-xs text-red-600 dark:text-red-400 hover:bg-red-50 dark:hover:bg-red-950/30 rounded-xl font-bold transition-all" title="Cancel Reservation">
            Cancel
          </button>
        `
            : ''
        }
      </div>
    `;

    listContainer.appendChild(card);
  });

  openModal('modalMySlips');
}

async function displayPickupPassById(numericId) {
  try {
    const res = await fetch(`/api/reservations/slip/${numericId}`);
    if (res.ok) {
      const data = await res.json();
      if (data.success && data.slip) {
        closeModal('modalMySlips');
        displayPickupPass({
          id: data.slip.reservationCode,
          numericId: data.slip.reservationId,
          status: data.slip.status,
          paymentMethod: data.slip.paymentMethod,
          qrToken: data.slip.qrToken,
          qrSvg: data.slip.qrSvg,
          studentName: data.slip.studentName,
          studentId: data.slip.studentNo,
          totalAmount: data.slip.totalAmount,
          items: data.slip.items
        });
        return;
      }
    }
  } catch (err) {
    console.warn('Could not fetch live slip, falling back to local state.', err);
  }
  const localRes = getState().reservations.find((r) => r.numericId === numericId);
  if (localRes) {
    closeModal('modalMySlips');
    displayPickupPass(localRes);
  }
}

async function cancelReservation(numericId, resCode) {
  try {
    const res = await fetch('/api/reservations/cancel', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ reservation_id: numericId })
    });
    const data = await res.json();
    if (!res.ok || !data.success) {
      showToast('Cancellation Failed', data.error || 'Could not cancel reservation.');
      return;
    }

    await refreshFromServer();
    showToast('Reservation Cancelled', `Slip ${resCode} cancelled.${data.refunded ? ' Refund logged.' : ''}`);
    openMySlipsModal();
    renderStudentCatalog();
    renderNotifications();
  } catch (err) {
    showToast('Network Error', 'Failed to cancel reservation.');
  }
}

// =====================================================================
// Student View: Waitlist Join Modal (FR-04)
// =====================================================================
let activeWaitlistBookId = null;

function openWaitlistModal(bookId) {
  const state = getState();
  const book = state.books.find((b) => b.id === bookId);
  if (!book) return;

  activeWaitlistBookId = bookId;
  document.getElementById('waitlistBookTitle').innerText = book.title;
  document.getElementById('waitlistBookMeta').innerText = `${book.courseCode} • ${book.edition} • Mandated by Syllabus`;

  openModal('modalWaitlist');
}

async function handleWaitlistSubmit(e) {
  e.preventDefault();
  if (!activeWaitlistBookId) return;

  try {
    const res = await fetch('/api/waitlist/join', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ edition_id: activeWaitlistBookId })
    });
    const data = await res.json();
    if (!res.ok || !data.success) {
      showToast('Waitlist Notice', data.error || 'Could not join waitlist.');
      closeModal('modalWaitlist');
      return;
    }

    await refreshFromServer();
    closeModal('modalWaitlist');
    showToast('Waitlist Joined', 'Saved in MySQL. You will be alerted once stock arrives.');
    renderNotifications();
  } catch (err) {
    showToast('Network Error', 'Unable to join waitlist.');
  }
}

// =====================================================================
// Student View: Resale Book Submission (FR-05)
// =====================================================================
function handleSellPriceChange() {
  const priceInput = document.getElementById('sellPrice');
  const feeDisplay = document.getElementById('sellFeeDisplay');
  const payoutDisplay = document.getElementById('sellPayoutDisplay');

  if (!priceInput) return;
  const price = parseFloat(priceInput.value) || 0;
  const fee = Math.round(price * 0.1);
  const payout = price - fee;

  if (feeDisplay) feeDisplay.innerText = `BDT ${fee.toLocaleString()}`;
  if (payoutDisplay) payoutDisplay.innerText = `BDT ${payout.toLocaleString()}`;
}

async function handleSellSubmit(e) {
  e.preventDefault();
  const courseSelect = document.getElementById('sellCourse');
  const bookId = parseInt(courseSelect.value, 10);
  const condition = document.getElementById('sellCondition').value;
  const askingPrice = parseFloat(document.getElementById('sellPrice').value);

  try {
    const res = await fetch('/api/used/list', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        edition_id: bookId,
        declared_condition: condition,
        asking_price: askingPrice
      })
    });
    const data = await res.json();
    if (!res.ok || !data.success) {
      showToast('Submission Error', data.error || 'Failed to submit book for resale.');
      return;
    }

    await refreshFromServer();
    closeModal('modalSellBook');
    e.target.reset();
    handleSellPriceChange();
    renderNotifications();
    showToast('Book Submitted for Intake', 'Saved to MySQL. Drop off textbook at Level 3 counter for grading.');
  } catch (err) {
    showToast('Network Error', 'Unable to submit listing.');
  }
}

// =====================================================================
// Faculty / Instructor View: Syllabus Adoption (FR-11)
// =====================================================================
function renderInstructorCourseSelect() {
  const state = getState();
  const select = document.getElementById('insCourse');
  if (!select) return;

  select.innerHTML = '';
  state.courses.forEach((c) => {
    const prog = state.programmes.find((p) => p.id === c.programmeId) || { code: '' };
    const opt = document.createElement('option');
    opt.value = c.id;
    opt.innerText = `${c.code} - ${c.title} (${prog.code} Sem ${c.semester})`;
    select.appendChild(opt);
  });
}

function renderInstructorTable() {
  const state = getState();
  const tbody = document.getElementById('instructorSyllabusTable');
  if (!tbody) return;

  tbody.innerHTML = '';

  state.books.forEach((book) => {
    const row = document.createElement('tr');
    row.className = 'hover:bg-slate-50 dark:hover:bg-slate-700/40 transition-all';
    row.innerHTML = `
      <td class="py-3 px-3">
        <span class="font-mono font-bold text-slate-800 dark:text-slate-200 text-xs">${book.courseCode}</span>
        <span class="block text-[11px] text-slate-500 dark:text-slate-400">${book.courseTitle}</span>
      </td>
      <td class="py-3 px-3">
        <span class="font-semibold text-slate-900 dark:text-white text-xs">${book.title}</span>
        <span class="block text-[11px] text-red-600 dark:text-red-400 font-semibold">${book.edition}</span>
        <span class="block text-[10px] font-mono text-slate-400 dark:text-slate-500 mt-0.5">ISBN: ${book.isbn || 'N/A'}</span>
      </td>
      <td class="py-3 px-3 text-center">
        <span class="font-extrabold text-slate-800 dark:text-slate-200 text-xs">${book.enrolment}</span>
        <span class="block text-[10px] text-slate-400">Target: ${book.term}</span>
      </td>
      <td class="py-3 px-3">
        <span class="px-2.5 py-1 rounded-full text-[10px] font-bold bg-emerald-100 dark:bg-emerald-950/60 text-emerald-800 dark:text-emerald-300 border border-emerald-200 dark:border-emerald-700 inline-flex items-center gap-1">
          <svg class="w-3 h-3 text-emerald-600 dark:text-emerald-400" fill="currentColor" viewBox="0 0 20 20"><path fill-rule="evenodd" d="M16.707 5.293a1 1 0 010 1.414l-8 8a1 1 0 01-1.414 0l-4-4a1 1 0 011.414-1.414L8 12.586l7.293-7.293a1 1 0 011.414 0z" clip-rule="evenodd"/></svg>
          Locked (${book.confirmedBy})
        </span>
      </td>
      <td class="py-3 px-3 text-right">
        <button onclick="lockSyllabusAlert('${book.title.replace(/'/g, "\\'")}')" class="text-xs font-bold text-red-600 dark:text-red-400 hover:underline">
          View Lock
        </button>
      </td>
    `;
    tbody.appendChild(row);
  });
}

async function handleSyllabusSubmit(e) {
  e.preventDefault();
  const courseId = parseInt(document.getElementById('insCourse').value, 10);
  const title = document.getElementById('insTitle').value.trim();
  const author = document.getElementById('insAuthor').value.trim();
  const edition = document.getElementById('insEdition').value.trim();
  const isbn = document.getElementById('insIsbn').value.trim();
  const term = document.getElementById('insTerm').value.trim() || 'September 2026';
  const enrolment = parseInt(document.getElementById('insEnrolment').value, 10);
  const priceEl = document.getElementById('insPrice');
  const newPrice = priceEl ? parseFloat(priceEl.value) || 1900 : 1900;

  try {
    const res = await fetch('/api/instructor/booklist', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        course_id: courseId,
        title: title,
        author: author,
        edition: edition,
        isbn: isbn,
        term: term,
        expected_enrolment: enrolment,
        new_price: newPrice
      })
    });
    const data = await res.json();
    if (!res.ok || !data.success) {
      showToast('Submission Failed', data.error || 'Could not save syllabus adoption.');
      return;
    }

    await refreshFromServer();
    e.target.reset();
    document.getElementById('insTerm').value = 'September 2026';
    if (priceEl) priceEl.value = '1900';

    renderInstructorTable();
    renderNotifications();
    showToast('Syllabus Locked in MySQL', data.message || `Added "${title}" to official requirements.`);
  } catch (err) {
    showToast('Network Error', 'Unable to submit syllabus adoption.');
  }
}

function lockSyllabusAlert(title) {
  showToast('Syllabus Locked', `"${title}" is locked in MySQL for Term September 2026. Feeds into FR-13 Forecast Engine.`);
}

// =====================================================================
// Store Owner / Admin Dashboard (FR-13, FR-14, FR-15, FR-17)
// =====================================================================
function switchAdminTab(tabName) {
  ['forecast', 'intake', 'pos', 'ledger', 'academic'].forEach((t) => {
    const btn = document.getElementById(`tab-btn-${t}`);
    const pane = document.getElementById(`admin-tab-${t}`);
    if (!btn || !pane) return;

    if (t === tabName) {
      btn.className =
        'px-4 py-2 text-xs font-bold rounded-xl bg-slate-900 dark:bg-red-600 text-white shadow-sm transition-all flex items-center gap-1.5';
      pane.classList.remove('hidden');
    } else {
      btn.className =
        'px-4 py-2 text-xs font-bold rounded-xl text-slate-600 dark:text-slate-400 hover:text-slate-900 dark:hover:text-white transition-all flex items-center gap-1.5';
      pane.classList.add('hidden');
    }
  });

  if (tabName === 'academic') {
    renderCurriculumManagement();
  }
}

async function saveSemesterConfig() {
  const input = document.getElementById('adminTotalSemestersInput');
  if (!input) return;

  const count = parseInt(input.value, 10);
  if (isNaN(count) || count < 1 || count > 12) {
    showToast('Invalid Semesters', 'Please enter a valid semester count between 1 and 12.');
    return;
  }

  try {
    const res = await fetch('/api/admin/semesters', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ total_semesters: count })
    });
    const data = await res.json();
    if (!res.ok || !data.success) {
      showToast('Update Failed', data.error || 'Could not update semester count.');
      return;
    }

    await refreshFromServer();
    renderCurriculumManagement();
    showToast('Semesters Configured', `Saved to MySQL: ${count} academic semesters now configured.`);
  } catch (err) {
    showToast('Network Error', 'Unable to save semester configuration.');
  }
}

async function handleAdminAddProgram(e) {
  e.preventDefault();
  const codeInput = document.getElementById('adminNewProgCode');
  const nameInput = document.getElementById('adminNewProgName');
  const buyRateInput = document.getElementById('adminNewProgBuyRate');
  const bufferInput = document.getElementById('adminNewProgBuffer');

  const code = codeInput.value.trim().toUpperCase();
  const name = nameInput.value.trim();
  const buyRate = parseFloat(buyRateInput.value) || 0.65;
  const buffer = parseInt(bufferInput.value, 10) || 5;

  try {
    const res = await fetch('/api/admin/programmes', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ code, name, buy_rate: buyRate, buffer })
    });
    const data = await res.json();
    if (!res.ok || !data.success) {
      showToast('Registration Failed', data.error || 'Could not register curriculum.');
      return;
    }

    await refreshFromServer();
    codeInput.value = '';
    nameInput.value = '';
    renderCurriculumManagement();
    renderNotifications();
    showToast('Curriculum Saved in MySQL', `Registered "${name} (${code})".`);
  } catch (err) {
    showToast('Network Error', 'Unable to register curriculum.');
  }
}

async function handleAdminDeleteProgram(progId, progCode) {
  const state = getState();
  if (state.programmes.length <= 1) {
    showToast('Action Denied', 'At least one degree program must remain active.');
    return;
  }
  if (!confirm(`Remove curriculum "${progCode}" from MySQL database?`)) return;

  try {
    const res = await fetch(`/api/admin/programmes/${progId}`, { method: 'DELETE' });
    const data = await res.json();
    if (!res.ok || !data.success) {
      showToast('Cannot Remove', data.error || 'Could not delete programme.');
      return;
    }

    await refreshFromServer();
    renderCurriculumManagement();
    showToast('Curriculum Removed', `Program "${progCode}" deleted from MySQL.`);
  } catch (err) {
    showToast('Network Error', 'Unable to delete curriculum.');
  }
}

function renderCurriculumManagement() {
  const state = getState();
  const semInput = document.getElementById('adminTotalSemestersInput');
  if (semInput) semInput.value = state.totalSemesters || 9;

  const tbody = document.getElementById('adminCurriculumTableBody');
  if (!tbody) return;

  tbody.innerHTML = '';

  state.programmes.forEach((prog) => {
    const courseCount = state.courses.filter((c) => c.programmeId === prog.id).length;
    const bookCount = state.books.filter((b) => b.programmeId === prog.id).length;

    const row = document.createElement('tr');
    row.className = 'hover:bg-slate-50 dark:hover:bg-slate-700/40 transition-all text-xs';
    row.innerHTML = `
      <td class="py-3 px-3 font-mono font-bold text-slate-800 dark:text-slate-200">
        <span class="px-2 py-0.5 rounded bg-red-50 dark:bg-red-900/40 text-red-700 dark:text-red-300 border border-red-200 dark:border-red-700">${prog.code}</span>
      </td>
      <td class="py-3 px-3">
        <span class="font-semibold text-slate-900 dark:text-white">${prog.name}</span>
      </td>
      <td class="py-3 px-3 text-center font-bold text-slate-700 dark:text-slate-300">
        ${courseCount} Modules (${bookCount} Books)
      </td>
      <td class="py-3 px-3 text-right">
        <button onclick="handleAdminDeleteProgram(${prog.id}, '${prog.code}')" 
                class="px-2.5 py-1 text-red-600 dark:text-red-400 hover:bg-red-50 dark:hover:bg-red-950/40 rounded-lg text-xs font-bold transition-all" 
                title="Remove program">
          Remove
        </button>
      </td>
    `;
    tbody.appendChild(row);
  });
}

async function updateForecastParams() {
  const buyRateInput = document.getElementById('forecastBuyRateInput');
  const bufferInput = document.getElementById('forecastBufferInput');

  const buyRate = parseFloat(buyRateInput ? buyRateInput.value : 0.65) || 0.65;
  const buffer = parseInt(bufferInput ? bufferInput.value : 5, 10);

  try {
    const res = await fetch('/api/admin/forecast/params', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ buy_rate: buyRate, buffer: isNaN(buffer) ? 5 : buffer })
    });
    const data = await res.json();
    if (!res.ok || !data.success) {
      showToast('Update Error', data.error || 'Could not save forecast parameters.');
      return;
    }

    await refreshFromServer();
    renderForecastTable();
    updateOwnerKPIs();
    showToast('Forecast Saved in MySQL', `Model recalculated with Buy Rate: ${buyRate}, Buffer: ${buffer}.`);
  } catch (err) {
    showToast('Network Error', 'Failed to update forecast parameters.');
  }
}

function renderOwnerDashboard() {
  const state = getState();
  const buyRateInput = document.getElementById('forecastBuyRateInput');
  const bufferInput = document.getElementById('forecastBufferInput');
  if (buyRateInput) buyRateInput.value = state.forecastParams.buyRate;
  if (bufferInput) bufferInput.value = state.forecastParams.buffer;

  updateOwnerKPIs();
  renderForecastTable();
  renderIntakeTable();
  renderPosQuickFill();
  renderLedgerTable();
  renderCurriculumManagement();
}

function renderPosQuickFill() {
  const state = getState();
  const container = document.getElementById('posQuickFillContainer');
  if (!container) return;

  const activePasses = state.reservations.filter((r) => r.status === 'unpaid_reserved' || r.status === 'paid_reserved');
  if (activePasses.length === 0) {
    container.innerHTML = '<span class="text-[11px] text-slate-400">No pending pickup passes in queue.</span>';
    return;
  }

  let html = '<span class="text-[11px] text-slate-500 dark:text-slate-400 font-semibold">Active Passes:</span>';
  activePasses.slice(0, 4).forEach((r) => {
    const isPaid = r.status === 'paid_reserved';
    html += `
      <button onclick="fillPosToken('${r.qrToken}')" class="text-xs font-mono font-semibold ${isPaid ? 'text-emerald-600 dark:text-emerald-400' : 'text-red-600 dark:text-red-400'} hover:underline">
        [${r.id}: ${isPaid ? 'Prepaid ' + r.paymentMethod.toUpperCase() : 'Cash Due BDT ' + r.totalAmount.toLocaleString()}]
      </button>
    `;
  });
  container.innerHTML = html;
}

function updateOwnerKPIs() {
  const state = getState();

  const pendingCount = state.reservations.filter(
    (r) => r.status === 'unpaid_reserved' || r.status === 'paid_reserved'
  ).length;
  const kpiPending = document.getElementById('kpiPendingPickups');
  if (kpiPending) kpiPending.innerText = pendingCount;

  const intakeCount = state.usedListings.filter((ul) => ul.status === 'pending_inspection').length;
  const kpiIntake = document.getElementById('kpiIntakeQueue');
  if (kpiIntake) kpiIntake.innerText = intakeCount;

  const intakeTabBadge = document.getElementById('intakeTabCount');
  if (intakeTabBadge) intakeTabBadge.innerText = `(${intakeCount})`;

  let deficitCount = 0;
  state.books.forEach((b) => {
    const usedStock = state.usedListings.filter((ul) => ul.bookId === b.id && ul.status === 'available').length;
    const grossDemand = Math.ceil(b.enrolment * state.forecastParams.buyRate + state.forecastParams.buffer);
    const suggestedPO = Math.max(0, grossDemand - usedStock - b.qtyNew);
    if (suggestedPO > 0 || b.qtyNew <= b.qtyReserved) {
      deficitCount++;
    }
  });
  const kpiDeficits = document.getElementById('kpiDeficits');
  if (kpiDeficits) kpiDeficits.innerText = deficitCount;

  const grossTurnover = state.transactions
    .filter((t) => t.type === 'payment' || t.type === 'cash_settlement')
    .reduce((sum, t) => sum + t.amount, 0);
  const platformFees = state.transactions.reduce((sum, t) => sum + (t.fee || 0), 0);
  const kpiTurnover = document.getElementById('kpiTurnover');
  if (kpiTurnover) kpiTurnover.innerText = `BDT ${grossTurnover.toLocaleString()}`;
  const kpiFees = document.getElementById('kpiFees');
  if (kpiFees) kpiFees.innerText = `+BDT ${platformFees.toLocaleString()} fee`;
}

function renderForecastTable() {
  const state = getState();
  const tbody = document.getElementById('forecastTableBody');
  if (!tbody) return;

  tbody.innerHTML = '';

  state.books.forEach((b) => {
    const availableUsed = state.usedListings.filter((ul) => ul.bookId === b.id && ul.status === 'available').length;
    const grossDemand = Math.ceil(b.enrolment * state.forecastParams.buyRate + state.forecastParams.buffer);
    const suggestedOrder = Math.max(0, grossDemand - availableUsed - b.qtyNew);
    const estReorderCost = suggestedOrder * (b.newPrice * 0.7);

    const row = document.createElement('tr');
    row.className = 'hover:bg-slate-50 dark:hover:bg-slate-700/40 transition-all text-xs';
    row.innerHTML = `
      <td class="py-3 px-3 font-mono font-bold text-slate-800 dark:text-slate-200">${b.courseCode}</td>
      <td class="py-3 px-3">
        <span class="font-semibold text-slate-900 dark:text-white">${b.title}</span>
        <span class="block text-[10px] text-slate-500 dark:text-slate-400">${b.edition}</span>
      </td>
      <td class="py-3 px-3 text-center font-bold text-slate-700 dark:text-slate-300">${b.enrolment}</td>
      <td class="py-3 px-3 text-center">
        <span class="${b.qtyNew === 0 ? 'text-red-600 dark:text-red-400 font-extrabold' : 'text-slate-700 dark:text-slate-300 font-semibold'}">${b.qtyNew}</span>
        <span class="text-slate-400 text-[10px] block">(${b.qtyReserved} held)</span>
      </td>
      <td class="py-3 px-3 text-center font-semibold text-emerald-700 dark:text-emerald-400">${availableUsed}</td>
      <td class="py-3 px-3 text-center font-bold text-red-900 dark:text-red-300 bg-red-50/50 dark:bg-red-950/30">${grossDemand} Units</td>
      <td class="py-3 px-3 text-center font-black ${
        suggestedOrder > 0
          ? 'text-emerald-700 dark:text-emerald-300 bg-emerald-50 dark:bg-emerald-950/40'
          : 'text-slate-400 dark:text-slate-500 bg-slate-50 dark:bg-slate-700/30'
      }">
        ${suggestedOrder > 0 ? suggestedOrder + ' Units' : '0 (Sufficient)'}
      </td>
      <td class="py-3 px-3 text-right font-mono font-bold text-slate-800 dark:text-slate-200">BDT ${Math.round(
        estReorderCost
      ).toLocaleString()}</td>
    `;
    tbody.appendChild(row);
  });
}

function exportWholesalePO() {
  const state = getState();
  let csvContent = 'data:text/csv;charset=utf-8,';
  csvContent += 'Course Code,Book Title,Edition,ISBN,Enrolment,Stock On Hand,Used Stock,Gross Demand,Suggested PO,Wholesale Unit Price,Total Cost (BDT)\n';

  state.books.forEach((b) => {
    const availableUsed = state.usedListings.filter((ul) => ul.bookId === b.id && ul.status === 'available').length;
    const grossDemand = Math.ceil(b.enrolment * state.forecastParams.buyRate + state.forecastParams.buffer);
    const suggestedOrder = Math.max(0, grossDemand - availableUsed - b.qtyNew);
    const unitWholesale = Math.round(b.newPrice * 0.7);
    const totalCost = suggestedOrder * unitWholesale;

    csvContent += `"${b.courseCode}","${b.title}","${b.edition}","${b.isbn}",${b.enrolment},${b.qtyNew},${availableUsed},${grossDemand},${suggestedOrder},${unitWholesale},${totalCost}\n`;
  });

  const encodedUri = encodeURI(csvContent);
  const link = document.createElement('a');
  link.setAttribute('href', encodedUri);
  link.setAttribute('download', 'CampusPages_Wholesale_PO_September2026.csv');
  document.body.appendChild(link);
  link.click();
  document.body.removeChild(link);

  showToast('Wholesale PO Exported', 'Downloaded CampusPages_Wholesale_PO_September2026.csv');
}

function renderIntakeTable() {
  const state = getState();
  const tbody = document.getElementById('intakeTableBody');
  if (!tbody) return;

  tbody.innerHTML = '';
  const pending = state.usedListings.filter((ul) => ul.status === 'pending_inspection');

  if (pending.length === 0) {
    tbody.innerHTML = `
      <tr>
        <td colspan="8" class="text-center py-8 text-xs text-slate-400 dark:text-slate-500 italic">
          Used textbook intake queue is clear. No student submissions awaiting physical grading.
        </td>
      </tr>
    `;
    return;
  }

  pending.forEach((listing) => {
    const book = state.books.find((b) => b.id === listing.bookId) || {
      title: 'Course Book',
      edition: 'Latest Edition',
      courseCode: 'COURSE'
    };

    const row = document.createElement('tr');
    row.className = 'hover:bg-slate-50 dark:hover:bg-slate-700/40 transition-all text-xs';
    row.innerHTML = `
      <td class="py-3 px-3 font-mono font-bold text-slate-800 dark:text-slate-200">#LST-${String(listing.id).padStart(3, '0')}</td>
      <td class="py-3 px-3">
        <span class="font-semibold text-slate-800 dark:text-slate-200">${listing.sellerName}</span>
        <span class="block text-[10px] text-slate-400">${listing.sellerStudentId}</span>
      </td>
      <td class="py-3 px-3">
        <span class="font-semibold text-slate-900 dark:text-white">${book.title}</span>
        <span class="block text-[10px] text-slate-500 dark:text-slate-400">${book.edition} &bull; ${book.courseCode}</span>
      </td>
      <td class="py-3 px-3">
        <span class="px-2 py-0.5 rounded-full text-[10px] font-bold bg-amber-100 dark:bg-amber-950/60 text-amber-800 dark:text-amber-300 uppercase">${listing.declaredCondition}</span>
      </td>
      <td class="py-3 px-3 font-bold text-slate-700 dark:text-slate-200">BDT ${listing.askingPrice.toLocaleString()}</td>
      <td class="py-3 px-3">
        <select id="intakeGrade_${listing.id}" class="bg-slate-50 dark:bg-slate-700 border border-slate-200 dark:border-slate-600 rounded-lg px-2 py-1 text-xs font-semibold text-slate-800 dark:text-slate-200">
          <option value="good" ${listing.conditionGrade === 'good' ? 'selected' : ''}>Good (Minor wear)</option>
          <option value="like_new" ${listing.conditionGrade === 'like_new' ? 'selected' : ''}>Like New (Pristine)</option>
          <option value="fair" ${listing.conditionGrade === 'fair' ? 'selected' : ''}>Fair (Highlighting)</option>
        </select>
      </td>
      <td class="py-3 px-3">
        <div class="flex items-center gap-1">
          <span class="text-slate-400 font-bold">BDT</span>
          <input type="number" id="intakePrice_${listing.id}" value="${listing.approvedPrice || listing.askingPrice}" 
                 class="w-20 px-2 py-1 bg-slate-50 dark:bg-slate-700 border border-slate-200 dark:border-slate-600 rounded-lg text-xs font-bold text-slate-900 dark:text-white">
        </div>
      </td>
      <td class="py-3 px-3 text-right space-x-1.5 whitespace-nowrap">
        <button onclick="approveUsedListing(${listing.id})" 
                class="px-3 py-1.5 bg-emerald-600 hover:bg-emerald-700 text-white font-bold rounded-lg text-xs shadow-sm transition-all">
          Approve & List
        </button>
        <button onclick="rejectUsedListing(${listing.id})" 
                class="px-2.5 py-1.5 bg-slate-100 dark:bg-slate-700 hover:bg-red-100 dark:hover:bg-red-950/60 text-slate-600 dark:text-slate-300 hover:text-red-700 dark:hover:text-red-400 font-bold rounded-lg text-xs transition-all">
          Reject
        </button>
      </td>
    `;
    tbody.appendChild(row);
  });
}

async function approveUsedListing(listingId) {
  const gradeSelect = document.getElementById(`intakeGrade_${listingId}`);
  const priceInput = document.getElementById(`intakePrice_${listingId}`);
  const grade = gradeSelect ? gradeSelect.value : 'good';
  const approvedPrice = priceInput ? parseFloat(priceInput.value) : null;

  try {
    const res = await fetch('/api/admin/used/verify', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        listing_id: listingId,
        action: 'approve',
        condition_grade: grade,
        approved_price: approvedPrice
      })
    });
    const data = await res.json();
    if (!res.ok || !data.success) {
      showToast('Approval Error', data.error || 'Could not approve listing.');
      return;
    }

    await refreshFromServer();
    renderOwnerDashboard();
    renderNotifications();
    showToast('Intake Approved in MySQL', `Textbook listed at BDT ${data.approved_price}. Waitlisted students notified.`);
  } catch (err) {
    showToast('Network Error', 'Failed to approve used listing.');
  }
}

async function rejectUsedListing(listingId) {
  try {
    const res = await fetch('/api/admin/used/verify', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ listing_id: listingId, action: 'reject' })
    });
    const data = await res.json();
    if (!res.ok || !data.success) {
      showToast('Rejection Error', data.error || 'Could not reject listing.');
      return;
    }

    await refreshFromServer();
    renderOwnerDashboard();
    renderNotifications();
    showToast('Listing Rejected', 'Rejection saved in MySQL and seller notified.');
  } catch (err) {
    showToast('Network Error', 'Failed to reject listing.');
  }
}

// =====================================================================
// FR-15: POS QR Scanner & Counter Settlement Desk
// =====================================================================
function fillPosToken(token) {
  const input = document.getElementById('posTokenInput');
  if (input) input.value = token;
  verifyPickupToken();
}

async function verifyPickupToken() {
  const input = document.getElementById('posTokenInput');
  const resBox = document.getElementById('posResultBox');
  if (!input || !resBox) return;

  const token = input.value.trim();
  resBox.classList.remove('hidden');

  try {
    const response = await fetch('/api/admin/pickup/verify', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ qr_token: token })
    });
    const data = await response.json();

    if (!response.ok || !data.success) {
      resBox.className = 'p-4 rounded-2xl border border-red-300 dark:border-red-800 bg-red-50 dark:bg-red-950/40 text-xs space-y-1 fade-enter text-red-800 dark:text-red-200';
      resBox.innerHTML = `
        <div class="flex items-center gap-2 font-bold">
          <svg class="w-4 h-4 text-red-600" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M12 8v4m0 4h.01M21 12a9 9 0 11-18 0 9 9 0 0118 0z"/></svg>
          <span>Invalid or Expired QR Slip</span>
        </div>
        <p class="text-slate-600 dark:text-slate-400">${data.error || 'No matching reservation found.'}</p>
      `;
      return;
    }

    const res = data.reservation;
    const isCashDue = res.status === 'unpaid_reserved';
    const isPrepaid = res.status === 'paid_reserved';
    const isCompleted = res.status === 'completed';

    if (isCompleted) {
      resBox.className = 'p-4 rounded-2xl border border-red-300 dark:border-red-800 bg-red-50 dark:bg-red-950/40 text-xs space-y-2 fade-enter text-red-900 dark:text-red-200';
      resBox.innerHTML = `
        <div class="flex items-center justify-between font-bold">
          <span>Reservation Already Fulfilled: ${res.id}</span>
          <span class="px-2 py-0.5 bg-red-200 dark:bg-red-800 text-red-800 dark:text-red-100 rounded-full text-[10px]">HANDOVER COMPLETE</span>
        </div>
        <p class="text-slate-700 dark:text-slate-300">Student: <strong>${res.studentName}</strong> (${res.studentId})</p>
        <p class="text-slate-500 dark:text-slate-400">This QR pass has already been processed in MySQL.</p>
      `;
    } else if (isCashDue) {
      resBox.className = 'p-4 rounded-2xl border border-amber-300 dark:border-amber-800 bg-amber-50 dark:bg-amber-950/40 text-xs space-y-2 fade-enter';
      resBox.innerHTML = `
        <div class="flex items-center justify-between font-bold text-amber-900 dark:text-amber-200">
          <div class="flex items-center gap-2">
            <span class="w-2.5 h-2.5 rounded-full bg-amber-500"></span>
            <span>Valid Reservation: ${res.id}</span>
          </div>
          <span class="px-2.5 py-0.5 bg-amber-200 dark:bg-amber-900 text-amber-900 dark:text-amber-100 rounded-full text-[10px] font-extrabold uppercase tracking-wide">Unpaid (Cash Due)</span>
        </div>
        <p class="text-slate-700 dark:text-slate-300">Student: <strong>${res.studentName}</strong> (${res.studentId} &bull; ${res.programCode})</p>
        <div class="border-t border-amber-200 dark:border-amber-800 pt-2 space-y-1 text-slate-600 dark:text-slate-300">
          ${res.items.map((i) => `<div class="flex justify-between"><span>${i.title} (${i.isUsed ? 'Used' : 'New'})</span><span class="font-bold">BDT ${i.price.toLocaleString()}</span></div>`).join('')}
          <div class="border-t border-amber-200 dark:border-amber-800 pt-1.5 flex justify-between font-extrabold text-slate-900 dark:text-white text-sm">
            <span>Total Cash to Collect:</span>
            <span class="text-amber-900 dark:text-amber-300">BDT ${res.totalAmount.toLocaleString()}.00</span>
          </div>
        </div>
        <button onclick="completePickup(${res.numericId}, '${res.id}')" 
                class="w-full mt-2 py-2.5 bg-emerald-600 hover:bg-emerald-700 text-white font-bold rounded-xl transition-all shadow-sm flex items-center justify-center gap-2">
          <svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M5 13l4 4L19 7"/></svg>
          <span>Collect Cash & Complete Handover</span>
        </button>
      `;
    } else if (isPrepaid) {
      resBox.className = 'p-4 rounded-2xl border border-emerald-300 dark:border-emerald-800 bg-emerald-50 dark:bg-emerald-950/40 text-xs space-y-2 fade-enter';
      resBox.innerHTML = `
        <div class="flex items-center justify-between font-bold text-emerald-900 dark:text-emerald-200">
          <div class="flex items-center gap-2">
            <span class="w-2.5 h-2.5 rounded-full bg-emerald-500"></span>
            <span>Valid Reservation: ${res.id}</span>
          </div>
          <span class="px-2.5 py-0.5 bg-emerald-200 dark:bg-emerald-900 text-emerald-900 dark:text-emerald-100 rounded-full text-[10px] font-extrabold uppercase tracking-wide">Paid (${res.paymentMethod.toUpperCase()})</span>
        </div>
        <p class="text-slate-700 dark:text-slate-300">Student: <strong>${res.studentName}</strong> (${res.studentId} &bull; ${res.programCode})</p>
        <div class="border-t border-emerald-200 dark:border-emerald-800 pt-2 space-y-1 text-slate-600 dark:text-slate-300">
          ${res.items.map((i) => `<div class="flex justify-between"><span>${i.title} (${i.isUsed ? 'Used' : 'New'})</span><span class="font-bold text-emerald-900 dark:text-emerald-300">BDT ${i.price.toLocaleString()} (PAID)</span></div>`).join('')}
        </div>
        <button onclick="completePickup(${res.numericId}, '${res.id}')" 
                class="w-full mt-2 py-2.5 bg-red-600 hover:bg-red-700 text-white font-bold rounded-xl transition-all shadow-sm flex items-center justify-center gap-2">
          <svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M5 13l4 4L19 7"/></svg>
          <span>Confirm Handover & Release Textbooks</span>
        </button>
      `;
    } else {
      resBox.className = 'p-4 rounded-2xl border border-slate-300 dark:border-slate-700 bg-slate-50 dark:bg-slate-800 text-xs';
      resBox.innerHTML = `<p>Reservation ${res.id} has status: <strong>${res.status}</strong></p>`;
    }
  } catch (err) {
    showToast('Network Error', 'Unable to verify QR token.');
  }
}

async function completePickup(numericId, resCode) {
  try {
    const res = await fetch('/api/admin/pickup/complete', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ reservation_id: numericId })
    });
    const data = await res.json();
    if (!res.ok || !data.success) {
      showToast('Handover Error', data.error || 'Could not complete pickup.');
      return;
    }

    await refreshFromServer();
    renderOwnerDashboard();
    renderNotifications();

    const resBox = document.getElementById('posResultBox');
    if (resBox) {
      resBox.className = 'p-4 rounded-xl border border-emerald-300 dark:border-emerald-700 bg-white dark:bg-slate-800 text-emerald-800 dark:text-emerald-300 text-xs font-bold space-y-1 fade-enter';
      resBox.innerHTML = `
        <div class="flex items-center gap-2">
          <svg class="w-5 h-5 text-emerald-600 dark:text-emerald-400" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M5 13l4 4L19 7"/></svg>
          <span>Order ${resCode} Handover Complete!</span>
        </div>
        <p class="text-slate-600 dark:text-slate-400 font-normal">MySQL stock decremented and transaction committed to immutable audit ledger.</p>
      `;
    }

    showToast('Order Completed', data.cash_collected > 0 ? `Cash settlement of BDT ${data.cash_collected} logged.` : 'Prepaid pickup released.');
  } catch (err) {
    showToast('Network Error', 'Failed to complete handover.');
  }
}

function renderLedgerTable() {
  const state = getState();
  const tbody = document.getElementById('ledgerTableBody');
  if (!tbody) return;

  tbody.innerHTML = '';

  if (state.transactions.length === 0) {
    tbody.innerHTML = `
      <tr>
        <td colspan="6" class="text-center py-6 text-xs text-slate-400 dark:text-slate-500 italic">No transactions recorded yet.</td>
      </tr>
    `;
    return;
  }

  state.transactions.forEach((txn) => {
    const row = document.createElement('tr');
    row.className = 'hover:bg-slate-50 dark:hover:bg-slate-700/40 transition-all text-xs';
    row.innerHTML = `
      <td class="py-2.5 px-3 font-mono font-bold text-slate-800 dark:text-slate-200">${txn.id}</td>
      <td class="py-2.5 px-3 font-mono text-slate-600 dark:text-slate-400">${txn.reservationId || 'N/A'}</td>
      <td class="py-2.5 px-3">
        <span class="px-2 py-0.5 rounded-full text-[10px] font-bold ${
          txn.method === 'CASH'
            ? 'bg-amber-100 dark:bg-amber-950/60 text-amber-800 dark:text-amber-300'
            : 'bg-emerald-100 dark:bg-emerald-950/60 text-emerald-800 dark:text-emerald-300'
        }">${txn.method}</span>
      </td>
      <td class="py-2.5 px-3 font-bold text-slate-900 dark:text-white">BDT ${txn.amount.toLocaleString()}</td>
      <td class="py-2.5 px-3 text-slate-500 dark:text-slate-400">${txn.details}</td>
      <td class="py-2.5 px-3 text-slate-400 dark:text-slate-500 font-mono text-[11px]">${txn.createdAt}</td>
    `;
    tbody.appendChild(row);
  });
}

// =====================================================================
// Notifications Menu, Toast System, & Admin Reset
// =====================================================================
function toggleNotifications() {
  const menu = document.getElementById('notificationMenu');
  if (menu) menu.classList.toggle('hidden');
}

function renderNotifications() {
  const state = getState();
  const list = document.getElementById('notificationList');
  const badge = document.getElementById('notificationBadge');

  if (!list) return;
  list.innerHTML = '';

  const unreadCount = state.notifications.filter((n) => !n.read).length;

  if (badge) {
    if (unreadCount > 0) {
      badge.classList.remove('hidden');
    } else {
      badge.classList.add('hidden');
    }
  }

  if (state.notifications.length === 0) {
    list.innerHTML = '<div class="py-4 text-center text-xs text-slate-400 italic">No alerts.</div>';
    return;
  }

  state.notifications.slice(0, 10).forEach((n) => {
    const item = document.createElement('div');
    item.className = `p-2.5 rounded-xl text-xs border ${
      n.read
        ? 'bg-slate-50 dark:bg-slate-800/80 border-slate-100 dark:border-slate-700'
        : 'bg-red-50/70 dark:bg-red-950/50 border-red-100 dark:border-red-900'
    }`;
    item.innerHTML = `
      <p class="font-bold text-slate-900 dark:text-white">${n.title}</p>
      <p class="text-slate-600 dark:text-slate-300 text-[11px] mt-0.5">${n.message}</p>
      <span class="text-[9px] text-slate-400 mt-1 block">${n.time}</span>
    `;
    list.appendChild(item);
  });
}

async function markAllNotificationsRead() {
  try {
    await fetch('/api/notifications/read', { method: 'POST' });
    await refreshFromServer();
    renderNotifications();
    showToast('Alerts Cleared', 'All notifications marked as read.');
  } catch (err) {
    console.warn('Could not mark notifications read:', err);
  }
}

function showToast(title, message) {
  const container = document.getElementById('toastContainer');
  if (!container) return;

  const toast = document.createElement('div');
  toast.className =
    'bg-slate-900 dark:bg-slate-800 text-white px-4 py-3 rounded-2xl shadow-2xl border border-slate-700 max-w-sm pointer-events-auto fade-enter flex items-start gap-3';
  toast.innerHTML = `
    <div class="w-2 h-2 rounded-full bg-red-500 mt-1.5 flex-shrink-0"></div>
    <div class="flex-1">
      <p class="text-xs font-bold text-white">${title}</p>
      <p class="text-[11px] text-slate-300 mt-0.5 leading-relaxed">${message}</p>
    </div>
  `;

  container.appendChild(toast);

  setTimeout(() => {
    toast.style.opacity = '0';
    toast.style.transform = 'translateY(10px)';
    toast.style.transition = 'all 0.3s ease';
    setTimeout(() => toast.remove(), 300);
  }, 4200);
}

async function resetDemoData() {
  if (!confirm('Reset the MySQL database back to the initial seed state?')) return;
  try {
    const res = await fetch('/api/admin/reset', { method: 'POST' });
    const data = await res.json();
    if (!res.ok || !data.success) {
      showToast('Reset Failed', data.error || 'Could not reset MySQL database.');
      return;
    }
    location.reload();
  } catch (err) {
    showToast('Network Error', 'Failed to reset database.');
  }
}

// =====================================================================
// Modal Helpers
// =====================================================================
function openModal(id) {
  const modal = document.getElementById(id);
  if (modal) modal.classList.remove('hidden');
}

function closeModal(id) {
  const modal = document.getElementById(id);
  if (modal) modal.classList.add('hidden');
}

window.addEventListener('click', (e) => {
  if (e.target.classList.contains('backdrop-blur-sm')) {
    e.target.classList.add('hidden');
  }
});

window.addEventListener('keydown', (e) => {
  if (e.key === 'Escape') {
    document.querySelectorAll('.fixed.inset-0:not(.hidden)').forEach((m) => m.classList.add('hidden'));
    const notifMenu = document.getElementById('notificationMenu');
    if (notifMenu && !notifMenu.classList.contains('hidden')) {
      notifMenu.classList.add('hidden');
    }
  }
});

// =====================================================================
// Initialize Active Role View on DOM Loaded
// =====================================================================
window.addEventListener('DOMContentLoaded', () => {
  const state = getState();

  const savedTheme = localStorage.getItem('campuspages_theme') || 'light';
  applyTheme(savedTheme);

  const role = state.role || 'student';

  if (role === 'student') {
    renderProgramSelect();
    renderSemesterPills();
    renderCourseSearchDatalist();
    renderSellBookSelect();
    renderStudentCatalog();
    renderBundleHero();
  } else if (role === 'instructor') {
    renderInstructorCourseSelect();
    renderInstructorTable();
  } else if (role === 'owner') {
    renderOwnerDashboard();
  }

  renderNotifications();

  const searchInput = document.getElementById('globalSearch');
  if (searchInput) {
    searchInput.addEventListener('input', () => {
      renderStudentCatalog();
    });
  }
});
