function platformAdmin() {
  return {
    sessionToken: localStorage.getItem('session_token'),
    isAdmin: false,
    checking: true,

    tab: 'events',

    // Login
    loginUsername: '', loginPassphrase: '', loginError: '', loginLoading: false,

    // Events
    events: [],
    eventsLoading: false,
    eventSearch: '',
    eventError: '',
    busyEvent: null,

    // Users
    userName: '', userNewPass: '',
    userMsg: '', userError: '', userLoading: false,
    showUserDeleteConfirm: false,

    async init() {
      if (this.sessionToken) await this.checkAdmin();
      this.checking = false;
      if (this.isAdmin) await this.loadEvents();
    },

    async checkAdmin() {
      try {
        const res = await fetch('/api/platform-admin/status', {
          headers: { 'X-Session-Token': this.sessionToken },
        });
        if (res.ok) this.isAdmin = (await res.json()).is_admin;
      } catch (e) { /* ignore */ }
    },

    async login() {
      if (!this.loginUsername.trim() || !this.loginPassphrase.trim()) return;
      this.loginLoading = true; this.loginError = '';
      try {
        const res = await fetch('/api/accounts/session', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ username: this.loginUsername.trim(), passphrase: this.loginPassphrase }),
        });
        if (!res.ok) {
          const err = await res.json().catch(() => ({ detail: 'Invalid credentials' }));
          throw new Error(err.detail || 'Login failed');
        }
        const data = await res.json();
        localStorage.setItem('session_token', data.session_token);
        localStorage.setItem('session_username', data.username);
        this.sessionToken = data.session_token;
        await this.checkAdmin();
        if (this.isAdmin) {
          await this.loadEvents();
        } else {
          this.loginError = 'This account is not a platform admin.';
        }
      } catch (e) {
        this.loginError = e.message;
      } finally {
        this.loginLoading = false;
      }
    },

    logout() {
      // Lock the dashboard: forget the stored session in this browser so a reload
      // requires signing in again. Does not revoke the session server-side (use
      // Sign out on /me for that).
      localStorage.removeItem('session_token');
      localStorage.removeItem('session_username');
      this.sessionToken = null;
      this.isAdmin = false;
      this.loginUsername = ''; this.loginPassphrase = '';
    },

    // ── Events ───────────────────────────────────────────────────────

    async loadEvents() {
      this.eventsLoading = true; this.eventError = '';
      try {
        const res = await fetch('/api/platform-admin/events', {
          headers: { 'X-Session-Token': this.sessionToken },
        });
        if (!res.ok) throw new Error('Failed to load events');
        this.events = (await res.json()).events;
      } catch (e) {
        this.eventError = e.message;
      } finally {
        this.eventsLoading = false;
      }
    },

    get filteredEvents() {
      const q = this.eventSearch.trim().toLowerCase();
      if (!q) return this.events;
      // Match id, title or description — moderation starts from content, not ids
      return this.events.filter(e =>
        e.id.toLowerCase().includes(q) ||
        (e.title || '').toLowerCase().includes(q) ||
        (e.description || '').toLowerCase().includes(q)
      );
    },

    async setEventDeleted(ev, deleted) {
      if (this.busyEvent) return;
      this.busyEvent = ev.id; this.eventError = '';
      const action = deleted ? 'delete' : 'restore';
      try {
        const res = await fetch(`/api/platform-admin/events/${ev.id}/${action}`, {
          method: 'POST',
          headers: { 'X-Session-Token': this.sessionToken },
        });
        if (!res.ok) {
          const err = await res.json().catch(() => ({ detail: 'Action failed' }));
          throw new Error(err.detail || 'Action failed');
        }
        ev.deleted = deleted;
      } catch (e) {
        this.eventError = e.message;
      } finally {
        this.busyEvent = null;
      }
    },

    // ── Users ────────────────────────────────────────────────────────

    async resetPassphrase() {
      if (this.userLoading) return;
      if (!this.userName.trim() || !this.userNewPass.trim()) {
        this.userError = 'Enter a username and a new passphrase.'; return;
      }
      this.userLoading = true; this.userError = ''; this.userMsg = '';
      try {
        const res = await fetch('/api/platform-admin/users/reset-passphrase', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json', 'X-Session-Token': this.sessionToken },
          body: JSON.stringify({ username: this.userName.trim(), new_passphrase: this.userNewPass.trim() }),
        });
        const data = await res.json().catch(() => ({}));
        if (!res.ok) throw new Error(data.detail || 'Reset failed');
        this.userMsg = data.message || 'Passphrase reset.';
        this.userNewPass = '';
      } catch (e) {
        this.userError = e.message;
      } finally {
        this.userLoading = false;
      }
    },

    async deleteUser() {
      if (this.userLoading) return;
      if (!this.userName.trim()) { this.userError = 'Enter a username.'; return; }
      this.userLoading = true; this.userError = ''; this.userMsg = '';
      try {
        const res = await fetch('/api/platform-admin/users/delete', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json', 'X-Session-Token': this.sessionToken },
          body: JSON.stringify({ username: this.userName.trim() }),
        });
        const data = await res.json().catch(() => ({}));
        if (!res.ok) throw new Error(data.detail || 'Delete failed');
        this.userMsg = data.message || 'Account deleted.';
        this.showUserDeleteConfirm = false;
      } catch (e) {
        this.userError = e.message;
        this.showUserDeleteConfirm = false;
      } finally {
        this.userLoading = false;
      }
    },

    // ── Helpers ──────────────────────────────────────────────────────

    fmtDate(iso) {
      if (!iso) return '';
      const d = new Date(iso.length <= 10 ? iso + 'T00:00:00' : iso);
      return d.toLocaleDateString('en-US', { month: 'short', day: 'numeric', year: 'numeric' });
    },
  };
}
