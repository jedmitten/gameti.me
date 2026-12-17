function adminPage() {
  return {
    eventId: window.location.pathname.split('/')[2],
    adminToken: new URLSearchParams(window.location.search).get('key') || window.location.hash.slice(1) || '',
    adminData: null,           // full event + admin fields from /admin endpoint
    loading: false,
    error: '',
    tokenInput: '',

    // Action state
    view: 'overview',          // 'overview' | 'edit'
    showDeleteConfirm: false,
    deleting: false,
    restoring: false,
    copying: false,
    copyResult: null,          // { event_id, share_url, admin_token }
    copiedShare: false,
    copiedAdmin: false,
    actionError: '',

    // Edit form state (mirrors create.js)
    title: '',
    description: '',
    timezone: '',
    window_start: '',
    window_end: '',
    day_start_slot: 16,
    day_end_slot: 42,
    pickerStep: 'start',
    pickerYear: new Date().getFullYear(),
    pickerMonth: new Date().getMonth(),
    dragging: null,
    saving: false,
    editError: '',
    savedOk: false,

    async init() {
      if (this.adminToken) await this.load();
    },

    get deleted() {
      return !!(this.adminData && this.adminData.deleted);
    },

    async load() {
      if (!this.adminToken) return;
      this.loading = true;
      this.error = '';
      this.adminData = null;
      try {
        const res = await fetch(`/api/events/${this.eventId}/admin`, {
          headers: { 'X-Admin-Token': this.adminToken },
        });
        if (res.status === 403) throw new Error('Invalid admin token. Please check and try again.');
        if (!res.ok) {
          const err = await res.json().catch(() => ({ detail: 'Failed to load event' }));
          throw new Error(err.detail || 'Failed to load event');
        }
        this.adminData = await res.json();
        // A valid admin key proves this person created the event: let them answer as GM.
        localStorage.setItem('gm_admin_' + this.eventId, this.adminToken);
      } catch (e) {
        this.error = e.message;
        if (e.message.includes('Invalid admin token')) {
          this.adminToken = '';
          this.tokenInput = '';
        }
      } finally {
        this.loading = false;
      }
    },

    // ── Delete (recoverable) ─────────────────────────────────────────

    async deleteEvent() {
      if (this.deleting) return;
      this.deleting = true;
      this.actionError = '';
      try {
        const res = await fetch(`/api/events/${this.eventId}`, {
          method: 'DELETE',
          headers: { 'X-Admin-Token': this.adminToken },
        });
        if (res.status === 204 || res.ok) {
          this.showDeleteConfirm = false;
          await this.load();          // reload → shows deleted banner + restore
        } else {
          const err = await res.json().catch(() => ({ detail: 'Failed to delete event' }));
          this.actionError = err.detail || 'Failed to delete event';
          this.showDeleteConfirm = false;
        }
      } catch (e) {
        this.actionError = e.message;
        this.showDeleteConfirm = false;
      } finally {
        this.deleting = false;
      }
    },

    async restoreEvent() {
      if (this.restoring) return;
      this.restoring = true;
      this.actionError = '';
      try {
        const res = await fetch(`/api/events/${this.eventId}/restore`, {
          method: 'POST',
          headers: { 'X-Admin-Token': this.adminToken },
        });
        if (res.ok) {
          await this.load();
        } else {
          const err = await res.json().catch(() => ({ detail: 'Failed to restore event' }));
          this.actionError = err.detail || 'Failed to restore event';
        }
      } catch (e) {
        this.actionError = e.message;
      } finally {
        this.restoring = false;
      }
    },

    async copyEvent() {
      if (this.copying) return;
      this.copying = true;
      this.actionError = '';
      this.copyResult = null;
      try {
        const res = await fetch(`/api/events/${this.eventId}/copy`, {
          method: 'POST',
          headers: { 'X-Admin-Token': this.adminToken },
        });
        if (res.status === 201 || res.ok) {
          this.copyResult = await res.json();
        } else {
          const err = await res.json().catch(() => ({ detail: 'Failed to copy event' }));
          this.actionError = err.detail || 'Failed to copy event';
        }
      } catch (e) {
        this.actionError = e.message;
      } finally {
        this.copying = false;
      }
    },

    async copy(text, field) {
      const ok = await window.copyText(text);
      if (!ok) return;
      this[field] = true;
      setTimeout(() => { this[field] = false; }, 2000);
    },

    // ── Edit form ────────────────────────────────────────────────────

    openEdit() {
      const d = this.adminData;
      this.title = d.title || '';
      this.description = d.description || '';
      this.timezone = d.timezone || 'UTC';   // browser zone may not be one the server offers
      this.window_start = d.window_start;
      this.window_end = d.window_end;
      this.day_start_slot = d.day_start_slot;
      this.day_end_slot = d.day_end_slot;
      this.pickerStep = 'start';
      const start = new Date(d.window_start + 'T00:00:00');
      this.pickerYear = start.getFullYear();
      this.pickerMonth = start.getMonth();
      this.editError = '';
      this.savedOk = false;
      this.view = 'edit';
      this.$nextTick(() => this.updateFill());
    },

    cancelEdit() {
      this.view = 'overview';
    },

    async saveEdit() {
      if (!this.canSave || this.saving) return;
      this.saving = true;
      this.editError = '';
      try {
        const res = await fetch(`/api/events/${this.eventId}`, {
          method: 'PUT',
          headers: { 'Content-Type': 'application/json', 'X-Admin-Token': this.adminToken },
          body: JSON.stringify({
            title: this.title.trim(),
            description: this.description.trim() || null,
            timezone: this.timezone,
            window_start: this.window_start,
            window_end: this.window_end,
            day_start_slot: this.day_start_slot,
            day_end_slot: this.day_end_slot,
          }),
        });
        if (!res.ok) {
          const err = await res.json().catch(() => ({ detail: 'Failed to save' }));
          throw new Error(typeof err.detail === 'string' ? err.detail : 'Failed to save changes');
        }
        this.savedOk = true;
        await this.load();
        this.view = 'overview';
      } catch (e) {
        this.editError = e.message;
      } finally {
        this.saving = false;
      }
    },

    get canSave() {
      return this.title.trim() && this.window_start && this.window_end && this.day_end_slot > this.day_start_slot;
    },

    // ── Date picker (ported from create.js) ──────────────────────────

    get todayStr() {
      const d = new Date();
      return `${d.getFullYear()}-${String(d.getMonth()+1).padStart(2,'0')}-${String(d.getDate()).padStart(2,'0')}`;
    },

    get canGoPrev() {
      const now = new Date();
      return !(this.pickerYear === now.getFullYear() && this.pickerMonth === now.getMonth());
    },

    get pickerMonthLabel() {
      return new Date(this.pickerYear, this.pickerMonth).toLocaleString('default', { month: 'long', year: 'numeric' });
    },

    get pickerCells() {
      const first = new Date(this.pickerYear, this.pickerMonth, 1);
      const days  = new Date(this.pickerYear, this.pickerMonth + 1, 0).getDate();
      const cells = [];
      for (let i = 0; i < first.getDay(); i++) cells.push({ blank: true });
      for (let d = 1; d <= days; d++) {
        const date = `${this.pickerYear}-${String(this.pickerMonth+1).padStart(2,'0')}-${String(d).padStart(2,'0')}`;
        cells.push({ date, day: d, blank: false });
      }
      return cells;
    },

    get rangeDays() {
      if (!this.window_start || !this.window_end) return 0;
      const a = new Date(this.window_start), b = new Date(this.window_end);
      return Math.round((b - a) / 86400000) + 1;
    },

    prevMonth() {
      if (!this.canGoPrev) return;
      if (this.pickerMonth === 0) { this.pickerMonth = 11; this.pickerYear--; }
      else this.pickerMonth--;
    },

    nextMonth() {
      if (this.pickerMonth === 11) { this.pickerMonth = 0; this.pickerYear++; }
      else this.pickerMonth++;
    },

    pickDate(cell) {
      if (cell.blank || cell.date < this.todayStr) return;
      if (this.pickerStep === 'start') {
        this.window_start = cell.date;
        this.window_end   = '';
        this.pickerStep   = 'end';
      } else {
        if (cell.date < this.window_start) {
          this.window_end   = this.window_start;
          this.window_start = cell.date;
        } else {
          this.window_end = cell.date;
        }
        this.pickerStep = 'start';
      }
    },

    clearDates() {
      this.window_start = '';
      this.window_end   = '';
      this.pickerStep   = 'start';
    },

    getCellClass(cell) {
      if (cell.blank) return 'cal-cell blank';
      let cls = 'cal-cell';
      if (cell.date < this.todayStr) return cls + ' past';
      if (cell.date === this.todayStr) cls += ' today';
      if (this.window_start && this.window_end) {
        if (cell.date === this.window_start) cls += ' range-start';
        else if (cell.date === this.window_end) cls += ' range-end';
        else if (cell.date > this.window_start && cell.date < this.window_end) cls += ' in-range';
      } else if (cell.date === this.window_start) {
        cls += ' selected';
      }
      return cls;
    },

    fmtDate(iso) {
      if (!iso) return '';
      const [y, m, d] = iso.split('-');
      return new Date(+y, +m-1, +d).toLocaleDateString('en-US', { month: 'short', day: 'numeric', year: 'numeric' });
    },

    // ── Time range slider (30-min slots, 0-48) ───────────────────────

    isInRange(slot) {
      return slot >= this.day_start_slot && slot < this.day_end_slot;
    },

    formatSlot(slot) {
      const h = Math.floor(slot / 2);
      const half = slot % 2 === 1;
      const label = this.formatHour(h);
      if (!half) return label;
      return `${label.slice(0, -2)}:30${label.slice(-2)}`;
    },

    formatHour(h) {
      if (h === 0)  return '12am';
      if (h < 12)  return h + 'am';
      if (h === 12) return '12pm';
      return (h - 12) + 'pm';
    },

    get slotRangeLabel() {
      const slots = this.day_end_slot - this.day_start_slot;
      const hrs = Math.floor(slots / 2);
      if (slots % 2 === 0) return `${hrs} hr${hrs === 1 ? '' : 's'}`;
      return `${hrs}.5 hrs`;
    },

    _slotFromX(x) {
      const track = document.getElementById('time-track');
      if (!track) return 0;
      const rect = track.getBoundingClientRect();
      const ratio = Math.max(0, Math.min(1, (x - rect.left) / rect.width));
      return Math.round(ratio * 48);
    },

    trackClick(e) {
      if (e.target.classList.contains('time-handle-pill')) return;
      const clientX = e.touches ? e.touches[0].clientX : e.clientX;
      const slot = this._slotFromX(clientX);
      const distStart = Math.abs(slot - this.day_start_slot);
      const distEnd   = Math.abs(slot - this.day_end_slot);
      if (distStart <= distEnd) {
        this.day_start_slot = Math.min(slot, this.day_end_slot - 1);
      } else {
        this.day_end_slot = Math.max(slot, this.day_start_slot + 1);
      }
      this.updateFill();
    },

    startDrag(which, e) {
      this.dragging = which;
      const move = (ev) => {
        const clientX = ev.touches ? ev.touches[0].clientX : ev.clientX;
        const slot = this._slotFromX(clientX);
        if (which === 'start') {
          this.day_start_slot = Math.max(0, Math.min(slot, this.day_end_slot - 1));
        } else {
          this.day_end_slot = Math.min(48, Math.max(slot, this.day_start_slot + 1));
        }
        this.updateFill();
      };
      const up = () => {
        this.dragging = null;
        document.removeEventListener('mousemove', move);
        document.removeEventListener('mouseup', up);
        document.removeEventListener('touchmove', move);
        document.removeEventListener('touchend', up);
      };
      document.addEventListener('mousemove', move);
      document.addEventListener('mouseup', up);
      document.addEventListener('touchmove', move, { passive: false });
      document.addEventListener('touchend', up);
    },

    updateFill() {
      const fill = document.getElementById('time-fill');
      const track = document.getElementById('time-track');
      if (!fill || !track) return;
      const pct = (v) => (v / 48 * 100).toFixed(2) + '%';
      fill.style.left  = pct(this.day_start_slot);
      fill.style.width = pct(this.day_end_slot - this.day_start_slot);
    },

    // ── Display helpers ──────────────────────────────────────────────

    dayHoursLabel() {
      if (!this.adminData) return '';
      return this.formatSlot(this.adminData.day_start_slot) + ' – ' + this.formatSlot(this.adminData.day_end_slot);
    },
  };
}
