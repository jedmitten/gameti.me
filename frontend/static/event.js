function eventPage() {
  const eventId = window.location.pathname.split('/')[2];
  return {
    eventId,
    event: null,
    loading: true,
    error: '',
    activeTab: 'submit',

    // Submit tab state
    submitStep: 'name',
    name: '',
    nameChecking: false,
    nameError: '',
    nameRegistered: false,

    // Registration inline
    wantRegister: false,
    regEmail: '',
    regPassphrase: '',

    // Sign-in inline
    signInPassphrase: '',
    signInError: '',

    // GM: only the event creator's browser holds this event's admin token
    gmAdminToken: localStorage.getItem('gm_admin_' + eventId),
    asGm: false,   // opt-in: answering as GM shows the creator's own availability

    // Session
    sessionToken: localStorage.getItem('session_token'),
    sessionUsername: localStorage.getItem('session_username'),

    // Calendar state
    selectedDays: {},
    slots: {},

    // Calendar drag
    isDragging: false,
    dragStart: null,
    dragMode: null,

    // Time slot drag (anchor → cursor range fill, propagating anchor's color)
    isSlotDragging: false,
    slotDragColor: null,      // color being painted across the range
    slotDragDate: null,
    slotDragAnchor: null,     // slot number where the drag started
    slotDragSnapshot: null,   // day's slots before the drag, for live preview
    slotDragMoved: false,     // did the pointer actually leave the anchor?

    // Submission result. Without an account, this browser remembers the edit
    // token (and name) so the respondent can come back and change their answer.
    editToken: localStorage.getItem('edit_' + eventId),
    submitting: false,
    submitError: '',

    // Withdraw
    hasExistingSubmission: false,
    showWithdrawConfirm: false,
    withdrawing: false,
    withdrawError: '',

    // Results tab state
    results: null,
    resultsLoading: false,
    selectedResultDay: null,
    resultsInterval: null,

    async init() {
      try {
        const res = await fetch(`/api/events/${this.eventId}`);
        if (!res.ok) {
          const err = await res.json().catch(() => ({ detail: 'Event not found' }));
          this.error = err.detail || 'Failed to load event';
          this.loading = false;
          return;
        }
        this.event = await res.json();

        // Try to load existing submission if session exists
        if (this.sessionToken) {
          try {
            const subRes = await fetch(`/api/events/${this.eventId}/submissions/me`, {
              headers: { 'X-Session-Token': this.sessionToken }
            });
            if (subRes.ok) {
              const subData = await subRes.json();
              this._loadSubmission(subData);
              this.name = this.sessionUsername || '';
              this.hasExistingSubmission = true;
              this.submitStep = 'calendar';
            } else if (subRes.status === 401) {
              // Session expired
              localStorage.removeItem('session_token');
              localStorage.removeItem('session_username');
              this.sessionToken = null;
              this.sessionUsername = null;
            }
          } catch (e) {
            // Ignore — user hasn't submitted yet
          }
        } else if (this.editToken) {
          try {
            const subRes = await fetch(`/api/events/${this.eventId}/submissions/me`, {
              headers: { 'X-Edit-Token': this.editToken }
            });
            if (subRes.ok) {
              this._loadSubmission(await subRes.json());
              this.name = localStorage.getItem('edit_name_' + this.eventId) || '';
              this.hasExistingSubmission = true;
              this.submitStep = 'calendar';
            } else if (subRes.status === 401 || subRes.status === 404) {
              this._forgetEditToken();  // stale or withdrawn
            }
          } catch (e) { /* ignore: offline, try again later */ }
        }
      } catch (e) {
        this.error = 'Failed to load event. Please try again.';
      }
      this.loading = false;

      // Add global mouseup listener for drag
      window.addEventListener('mouseup', () => {
        this.isDragging = false;
        this.endSlotDrag();
      });
    },

    _rememberEditToken(token) {
      this.editToken = token;
      localStorage.setItem('edit_' + this.eventId, token);
      localStorage.setItem('edit_name_' + this.eventId, this.name.trim());
    },

    _forgetEditToken() {
      this.editToken = null;
      localStorage.removeItem('edit_' + this.eventId);
      localStorage.removeItem('edit_name_' + this.eventId);
    },

    _loadSubmission(data) {
      if (!data || !data.availability) return;
      const newSlots = {};
      const newDays = {};
      for (const item of data.availability) {
        newDays[item.date] = true;
        if (!newSlots[item.date]) newSlots[item.date] = {};
        newSlots[item.date][item.slot] = item.status;
      }
      this.selectedDays = newDays;
      this.slots = newSlots;
    },

    // Computed: months in range
    get visibleMonths() {
      if (!this.event) return [];
      const months = [];
      const start = new Date(this.event.window_start + 'T00:00:00');
      const end = new Date(this.event.window_end + 'T00:00:00');
      const todayStr = new Date().toISOString().slice(0, 10);

      let year = start.getFullYear();
      let month = start.getMonth();
      const endYear = end.getFullYear();
      const endMonth = end.getMonth();

      while (year < endYear || (year === endYear && month <= endMonth)) {
        const first = new Date(year, month, 1);
        const daysInMonth = new Date(year, month + 1, 0).getDate();
        const startDow = first.getDay();
        const label = first.toLocaleString('default', { month: 'long', year: 'numeric' });

        const cells = [];
        for (let i = 0; i < startDow; i++) cells.push({ blank: true, inWindow: false });
        for (let d = 1; d <= daysInMonth; d++) {
          const date = `${year}-${String(month + 1).padStart(2, '0')}-${String(d).padStart(2, '0')}`;
          const inWindow = date >= this.event.window_start && date <= this.event.window_end;
          cells.push({
            blank: false,
            date,
            day: d,
            inWindow,
            isSelected: !!this.selectedDays[date],
            isToday: date === todayStr,
          });
        }

        months.push({ year, month, label, cells });

        month++;
        if (month > 11) { month = 0; year++; }
      }

      return months;
    },

    get availableSlots() {
      if (!this.event) return [];
      const slots = [];
      for (let s = this.event.day_start_slot; s < this.event.day_end_slot; s++) {
        slots.push(s);
      }
      return slots;
    },

    get sortedSelectedDays() {
      return Object.keys(this.selectedDays).filter(d => this.selectedDays[d]).sort();
    },

    get submissionSummary() {
      let yes = 0, maybe = 0;
      for (const date of Object.keys(this.slots)) {
        for (const slot of Object.keys(this.slots[date])) {
          const s = this.slots[date][slot];
          if (s === 'yes') yes++;
          else if (s === 'maybe') maybe++;
        }
      }
      return { days: this.sortedSelectedDays.length, yes, maybe };
    },

    get canSubmit() {
      const summary = this.submissionSummary;
      const hasSlots = summary.yes + summary.maybe > 0;
      const hasName = (this.name && this.name.trim()) || this.sessionUsername;
      return hasSlots && hasName && !this.submitting;
    },

    get topSlots() {
      if (!this.results || !this.results.slots) return [];
      // Merge contiguous slots on the same day with identical counts into one
      // block, so e.g. 3:00, 3:30, 4:00 collapse into a single "3pm–4:30pm" row.
      const sorted = [...this.results.slots].sort((a, b) =>
        a.date === b.date ? a.slot - b.slot : (a.date < b.date ? -1 : 1));
      const blocks = [];
      for (const s of sorted) {
        const prev = blocks[blocks.length - 1];
        if (prev && prev.date === s.date && s.slot === prev.endSlot + 1 &&
            prev.yes === s.yes && prev.maybe === s.maybe &&
            prev.gm === s.gm && prev.unavailable === s.unavailable &&
            this.namesLine(prev) === this.namesLine(s)) {
          prev.endSlot = s.slot;
        } else {
          blocks.push({
            date: s.date, startSlot: s.slot, endSlot: s.slot,
            yes: s.yes, maybe: s.maybe, score: s.score,
            gm: s.gm, unavailable: s.unavailable,
            yes_names: s.yes_names, maybe_names: s.maybe_names,
            unavailable_names: s.unavailable_names,
          });
        }
      }
      return blocks.sort((a, b) => b.score - a.score).slice(0, 5);
    },

    // Named events only: "✅ Rick, Tom · 🤔 Will · ❌ Jed".
    namesLine(slot) {
      if (!slot.yes_names) return '';
      return [['✅', slot.yes_names], ['🤔', slot.maybe_names], ['❌', slot.unavailable_names]]
        .filter(([, names]) => names && names.length)
        .map(([icon, names]) => icon + ' ' + names.join(', '))
        .join(' · ');
    },

    gmBadge(gm) {
      return { yes: 'GM can', maybe: 'GM maybe', no: "GM can't" }[gm] || '';
    },

    gmBadgeClass(gm) {
      return gm ? gm + '-badge' : '';
    },

    async checkName() {
      // If already signed in via session, skip to calendar
      if (this.sessionUsername) {
        this.name = this.sessionUsername;
        this.submitStep = 'calendar';
        return;
      }

      if (!this.name.trim()) return;
      this.nameChecking = true;
      this.nameError = '';
      try {
        const res = await fetch('/api/accounts/check-username', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ username: this.name.trim() })
        });
        if (!res.ok) throw new Error('Failed to check name');
        const data = await res.json();
        if (!data.available) {
          // Name is registered — show sign-in
          this.nameRegistered = true;
          this.submitStep = 'auth';
        } else {
          // Name is free — proceed to calendar
          this.submitStep = 'calendar';
        }
      } catch (e) {
        this.nameError = e.message;
      } finally {
        this.nameChecking = false;
      }
    },

    toggleDay(date) {
      if (this.selectedDays[date]) {
        // Deselect
        const newDays = { ...this.selectedDays };
        delete newDays[date];
        this.selectedDays = newDays;
        const newSlots = { ...this.slots };
        delete newSlots[date];
        this.slots = newSlots;
      } else {
        this.selectedDays = { ...this.selectedDays, [date]: true };
        if (!this.slots[date]) {
          this.slots = { ...this.slots, [date]: {} };
        }
      }
    },

    startDrag(cell) {
      this.isDragging = true;
      this.dragStart = cell.date;
      this.dragMode = this.selectedDays[cell.date] ? 'deselect' : 'select';
    },

    continueDrag(cell) {
      if (!this.isDragging) return;
      if (this.dragMode === 'select' && !this.selectedDays[cell.date]) {
        this.selectedDays = { ...this.selectedDays, [cell.date]: true };
        if (!this.slots[cell.date]) {
          this.slots = { ...this.slots, [cell.date]: {} };
        }
      } else if (this.dragMode === 'deselect' && this.selectedDays[cell.date]) {
        const newDays = { ...this.selectedDays };
        delete newDays[cell.date];
        this.selectedDays = newDays;
        const newSlots = { ...this.slots };
        delete newSlots[cell.date];
        this.slots = newSlots;
      }
    },

    // A plain click (no drag) cycles the single cell: Yes → Maybe → clear.
    toggleSlot(date, slot) {
      if (this.slotDragMoved) { this.slotDragMoved = false; return; }  // was a drag
      const current = (this.slots[date] && this.slots[date][slot]) || 'unset';
      const cycle = { 'unset': 'yes', 'yes': 'maybe', 'maybe': 'unset' };
      this._setSlot(date, slot, cycle[current]);
    },

    // Press: remember the anchor and the color to propagate (the anchor's own
    // color, or Yes if the anchor is empty). Painting waits for actual movement
    // so a plain click still cycles via toggleSlot.
    startSlotDrag(date, slot) {
      const current = (this.slots[date] && this.slots[date][slot]) || 'unset';
      this.isSlotDragging = true;
      this.slotDragMoved = false;
      this.slotDragDate = date;
      this.slotDragAnchor = slot;
      this.slotDragColor = current === 'unset' ? 'yes' : current;
      this.slotDragSnapshot = { ...(this.slots[date] || {}) };
    },

    // Grid-level pointer tracking for both mouse and touch. Resolving the cell
    // under the pointer with elementFromPoint (rather than per-cell mousemove)
    // means fast or zig-zag drags never skip cells or leave gaps, because the
    // whole anchor→cursor range is refilled from the snapshot on every move.
    slotPointerMove(e) {
      if (!this.isSlotDragging) return;
      // Mouse button released (possibly outside the grid) → the drag is over.
      if (e.type === 'mousemove' && e.buttons === 0) { this.endSlotDrag(); return; }
      const pt = e.touches ? e.touches[0] : e;
      if (!pt) return;
      const el = document.elementFromPoint(pt.clientX, pt.clientY);
      if (!el || el.dataset.slot === undefined || el.dataset.date !== this.slotDragDate) return;
      const slot = parseInt(el.dataset.slot, 10);
      // Don't paint until the pointer actually leaves the anchor, so a plain
      // click (with tiny jitter) still cycles via toggleSlot.
      if (slot === this.slotDragAnchor && !this.slotDragMoved) return;
      this.slotDragMoved = true;
      this._applySlotRange(slot);
    },

    endSlotDrag() {
      this.isSlotDragging = false;
      this.slotDragSnapshot = null;
    },

    // Fill every slot between the anchor and the cursor with the drag color,
    // rebuilt each move from the pre-drag snapshot so backing off un-paints.
    _applySlotRange(slot) {
      const date = this.slotDragDate;
      const lo = Math.min(this.slotDragAnchor, slot);
      const hi = Math.max(this.slotDragAnchor, slot);
      const dateSlots = { ...(this.slotDragSnapshot || {}) };
      for (let s = lo; s <= hi; s++) dateSlots[s] = this.slotDragColor;
      this.slots = { ...this.slots, [date]: dateSlots };
    },

    _setSlot(date, slot, status) {
      const dateSlots = { ...(this.slots[date] || {}) };
      if (status === 'unset') {
        delete dateSlots[slot];
      } else {
        dateSlots[slot] = status;
      }
      this.slots = { ...this.slots, [date]: dateSlots };
    },

    markAllDay(date, status) {
      const dateSlots = {};
      if (status !== 'unset') {
        for (const s of this.availableSlots) {
          dateSlots[s] = status;
        }
      }
      this.slots = { ...this.slots, [date]: dateSlots };
    },

    async submit() {
      if (!this.canSubmit || this.submitting) return;
      this.submitting = true;
      this.submitError = '';
      try {
        // Build availability array
        const availability = [];
        for (const date of Object.keys(this.slots)) {
          for (const slotStr of Object.keys(this.slots[date])) {
            const status = this.slots[date][slotStr];
            if (status && status !== 'unset') {
              availability.push({ date, slot: parseInt(slotStr, 10), status });
            }
          }
        }

        // A returning respondent without an account edits in place with their
        // edit token; everyone else submits (accounts update by session).
        const editing = this.hasExistingSubmission && this.editToken && !this.sessionToken;
        const body = editing ? { availability } : { name: this.name.trim(), availability };

        if (!editing && this.wantRegister && !this.sessionUsername) {
          body.register = true;
          if (this.regEmail) body.email = this.regEmail;
          if (this.regPassphrase) body.passphrase = this.regPassphrase;
        }

        const headers = { 'Content-Type': 'application/json' };
        if (this.sessionToken) headers['X-Session-Token'] = this.sessionToken;
        if (editing) headers['X-Edit-Token'] = this.editToken;
        if (this.gmAdminToken) {
          headers['X-Admin-Token'] = this.gmAdminToken;
          body.as_gm = this.asGm;
        }

        const res = await fetch(`/api/events/${this.eventId}/submissions`, {
          method: editing ? 'PUT' : 'POST',
          headers,
          body: JSON.stringify(body),
        });

        if (editing && (res.status === 401 || res.status === 404)) {
          // The remembered answer is gone (withdrawn or token stale): start fresh.
          this._forgetEditToken();
          this.hasExistingSubmission = false;
          this.submitting = false;
          return this.submit();
        }

        if (res.status === 409) {
          const err = await res.json().catch(() => ({}));
          if (err.registered) {
            this.nameRegistered = true;
            this.submitStep = 'auth';
            this.submitting = false;
            return;
          }
          throw new Error(err.message || 'Conflict error');
        }

        if (res.status === 403 && this.gmAdminToken) {
          // The stored admin key no longer matches; forget it and submit as a player.
          localStorage.removeItem('gm_admin_' + this.eventId);
          this.gmAdminToken = null;
          this.submitting = false;
          return this.submit();
        }

        if (!res.ok) {
          const err = await res.json().catch(() => ({ detail: 'Server error' }));
          throw new Error(err.detail || 'Failed to submit');
        }

        const data = await res.json();
        if (data.edit_token) this._rememberEditToken(data.edit_token);

        // If we registered, save session
        if (data.session_token) {
          localStorage.setItem('session_token', data.session_token);
          localStorage.setItem('session_username', this.name.trim());
          this.sessionToken = data.session_token;
          this.sessionUsername = this.name.trim();
        }

        this.hasExistingSubmission = true;
        this.submitStep = 'done';
      } catch (e) {
        this.submitError = e.message;
      } finally {
        this.submitting = false;
      }
    },

    async withdraw() {
      if (this.withdrawing) return;
      if (!this.editToken && !this.sessionToken) return;
      this.withdrawing = true;
      this.withdrawError = '';
      try {
        const headers = {};
        if (this.editToken) headers['X-Edit-Token'] = this.editToken;
        if (this.sessionToken) headers['X-Session-Token'] = this.sessionToken;

        const res = await fetch(`/api/events/${this.eventId}/submissions`, {
          method: 'DELETE',
          headers,
        });
        if (!res.ok) {
          const err = await res.json().catch(() => ({ detail: 'Failed to withdraw' }));
          throw new Error(err.detail || 'Failed to withdraw response');
        }
        // Clear local response state
        this.selectedDays = {};
        this.slots = {};
        this._forgetEditToken();
        this.hasExistingSubmission = false;
        this.showWithdrawConfirm = false;
        this.submitStep = 'withdrawn';
      } catch (e) {
        this.withdrawError = e.message;
        this.showWithdrawConfirm = false;
      } finally {
        this.withdrawing = false;
      }
    },

    async signIn() {
      if (!this.signInPassphrase.trim()) return;
      this.signInError = '';
      try {
        const res = await fetch('/api/accounts/session', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ username: this.name.trim(), passphrase: this.signInPassphrase }),
        });
        if (!res.ok) {
          const err = await res.json().catch(() => ({ detail: 'Invalid credentials' }));
          throw new Error(err.detail || 'Sign in failed');
        }
        const data = await res.json();
        localStorage.setItem('session_token', data.session_token);
        localStorage.setItem('session_username', data.username);
        this.sessionToken = data.session_token;
        this.sessionUsername = data.username;
        this.name = data.username;
        this.submitStep = 'calendar';
      } catch (e) {
        this.signInError = e.message;
      }
    },

    async logout() {
      if (this.sessionToken) {
        try {
          await fetch('/api/accounts/session', {
            method: 'DELETE',
            headers: { 'X-Session-Token': this.sessionToken },
          });
        } catch (e) { /* ignore */ }
      }
      localStorage.removeItem('session_token');
      localStorage.removeItem('session_username');
      this.sessionToken = null;
      this.sessionUsername = null;
      this.name = '';
      this.submitStep = 'name';
    },

    async loadResults(silent = false) {
      // Background polls are silent: don't toggle the loading state, which would
      // hide the results block and reset the user's scroll position.
      if (!silent) this.resultsLoading = true;
      try {
        const res = await fetch(`/api/events/${this.eventId}/results`);
        if (res.ok) {
          this.results = await res.json();
        }
      } catch (e) { /* ignore */ }
      if (!silent) this.resultsLoading = false;
    },

    async switchTab(tab) {
      if (tab === this.activeTab) return;
      if (tab === 'results') {
        this.activeTab = tab;
        await this.loadResults();
        this.resultsInterval = setInterval(() => this.loadResults(true), 30000);
      } else {
        if (this.resultsInterval) {
          clearInterval(this.resultsInterval);
          this.resultsInterval = null;
        }
        this.activeTab = tab;
      }
    },

    resetSubmit() {
      // Without an account, "another response" is a different person: submit
      // fresh rather than editing the answer this browser remembers.
      if (!this.sessionToken) this.hasExistingSubmission = false;
      this.submitStep = 'name';
      this.name = this.sessionUsername || '';
      this.selectedDays = {};
      this.slots = {};
      this.submitError = '';
      this.wantRegister = false;
      this.regEmail = '';
      this.regPassphrase = '';
      this.showWithdrawConfirm = false;
      this.withdrawError = '';
    },

    // Slots [start..end] inclusive, as a range ending at the close of the last
    // slot: slots 30–32 → "3pm–4:30pm"; one slot 29 → "2:30–3pm".
    formatBlockRange(startSlot, endSlot) {
      return `${formatSlot(startSlot)}–${formatSlot(endSlot + 1)}`;
    },

    formatDateLabel(date) {
      if (!date) return '';
      const d = new Date(date + 'T00:00:00');
      return d.toLocaleDateString('en-US', { weekday: 'short', month: 'short', day: 'numeric' });
    },

    getCalCellClass(cell) {
      if (cell.blank) return 'cal-cell blank';
      let cls = 'cal-cell';
      if (!cell.inWindow) cls += ' out-window';
      else {
        cls += ' in-window';
        if (this.selectedDays[cell.date]) cls += ' selected';
        if (cell.isToday) cls += ' today';
      }
      return cls;
    },

    getSlotCellClass(date, slot) {
      const status = (this.slots[date] && this.slots[date][slot]) || 'unset';
      return `hour-cell status-${status}`;
    },

    getResultCellClass(cell) {
      if (cell.blank) return 'cal-cell blank';
      let cls = 'cal-cell';
      if (!cell.inWindow) {
        cls += ' out-window';
      } else {
        cls += ' in-window';
        const heat = this.getDayHeatClass(cell.date);
        if (heat) cls += ' ' + heat;
        if (cell.date === this.selectedResultDay) cls += ' selected';
        if (cell.isToday) cls += ' today';
      }
      return cls;
    },

    getDayHeatClass(date) {
      if (!this.results || !this.results.slots) return '';
      const daySlots = this.results.slots.filter(s => s.date === date);
      if (daySlots.length === 0) return 'heat-none';
      const totalScore = daySlots.reduce((sum, s) => sum + s.score, 0);
      if (totalScore > 4) return 'heat-high';
      if (totalScore > 0) return 'heat-med';
      return 'heat-low';
    },

    getDaySlots(date) {
      if (!date || !this.results || !this.results.slots) return [];
      return this.results.slots.filter(s => s.date === date).sort((a, b) => a.slot - b.slot);
    },
  };
}
