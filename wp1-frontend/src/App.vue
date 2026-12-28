<template>
  <div id="app">
    <div id="replag-embed" data-wiki="en.wikipedia.org"></div>
    <header class="wp1r border-b border-chrome-edge bg-chrome">
      <nav
        class="flex h-12 items-center gap-2 px-3"
        aria-label="Main navigation"
      >
        <router-link to="/" class="wp1r-brand flex shrink-0 items-center gap-2">
          <span class="text-[15px] font-semibold">WP1</span>
        </router-link>
        <!-- Only the nav links scroll on narrow screens; the account
             controls stay reachable outside the scroller. -->
        <div
          class="ml-2 flex min-w-0 flex-1 items-center gap-0.5 overflow-x-auto"
        >
          <router-link
            v-for="item in navItems"
            :key="item.to"
            :to="item.to"
            class="wp1r-navlink"
            :class="{ 'wp1r-navlink-active': isActiveNav(item) }"
            >{{ item.label }}</router-link
          >
        </div>
        <div class="flex shrink-0 items-center gap-2.5 pl-2">
          <template v-if="username">
            <span
              class="hidden max-w-[160px] truncate text-sm text-ink sm:block"
              >{{ username }}</span
            >
            <span
              aria-hidden="true"
              class="flex h-6 w-6 items-center justify-center rounded-full border border-border bg-accent-tint-2 text-[11px] font-medium text-ink-2"
              >{{ username.charAt(0).toUpperCase() }}</span
            >
            <span
              aria-hidden="true"
              class="h-[18px] w-px bg-border-strong"
            ></span>
            <button
              type="button"
              class="cursor-pointer border-0 bg-transparent p-0 text-sm text-ink-2 hover:text-ink"
              @click="logout"
            >
              Log out
            </button>
          </template>
          <a v-else :href="loginInitiateUrl" class="wp1r-btn-primary h-7 px-3"
            >Login</a
          >
        </div>
      </nav>
    </header>
    <main class="main-content">
      <router-view></router-view>
    </main>
    <footer class="wp1r border-t border-chrome-edge bg-chrome">
      <div class="flex h-12 items-center gap-1 px-3">
        <span v-if="isSelectionsRoute" class="px-[9px] text-sm text-ink-2"
          >All times are local.</span
        >
        <span class="ml-auto"></span>
        <a
          href="https://en.wikipedia.org/wiki/Wikipedia_talk:Version_1.0_Editorial_Team/Index"
          target="_blank"
          rel="noopener noreferrer"
          class="wp1r-navlink"
        >
          Feedback
        </a>
        <a
          href="https://privacy.kiwix.org"
          target="_blank"
          rel="noopener noreferrer"
          class="wp1r-navlink"
        >
          Privacy Policy
        </a>
      </div>
    </footer>
  </div>
</template>

<script>
import { loginStore } from './store.js';

export default {
  name: 'app',
  data: function () {
    return {
      username: null,
      identifyCheck: 0,
      loginInitiateUrl: `${import.meta.env.VITE_API_URL}/oauth/initiate`,
      navItems: [
        { to: '/', label: 'Projects', prefix: null },
        { to: '/selections/user', label: 'Selections', prefix: '/selections' },
        { to: '/update', label: 'Manual Update', prefix: '/update' },
        { to: '/compare', label: 'Compare Projects', prefix: '/compare' },
        {
          to: '/assessments',
          label: 'Assessments by Project',
          prefix: '/assessments',
        },
      ],
    };
  },
  computed: {
    // Used by the footer's "All times are local." note, which only applies
    // to the Selections screens (other pages label times inline).
    isSelectionsRoute: function () {
      return this.$route.path.startsWith('/selections');
    },
  },
  methods: {
    isActiveNav: function (item) {
      if (item.prefix === null) {
        return !this.navItems.some(
          (other) =>
            other.prefix !== null && this.$route.path.startsWith(other.prefix)
        );
      }
      return this.$route.path.startsWith(item.prefix);
    },
    logout: async function () {
      await fetch(`${import.meta.env.VITE_API_URL}/oauth/logout`, {
        method: 'POST',
        credentials: 'include',
      });
      this.username = null;
      loginStore.isLoggedIn = false;
      this.$router.push({ path: `/` });
    },
    // Checks the session on load, on every navigation and whenever the tab
    // becomes visible again, so that logging out (or in) in another window
    // is picked up here instead of leaving this tab acting signed in.
    identify: async function () {
      // Checks can overlap (e.g. a navigation right after load); only the
      // most recent one may update the state, or a stale "signed in"
      // response could undo a newer "signed out" one.
      const check = ++this.identifyCheck;
      let data;
      try {
        const response = await fetch(
          `${import.meta.env.VITE_API_URL}/oauth/identify`,
          {
            credentials: 'include',
          }
        );
        if (check !== this.identifyCheck) {
          return;
        }
        if (response.status === 401) {
          this.username = null;
          loginStore.isLoggedIn = false;
          return;
        }
        if (!response.ok) {
          throw new Error(response.status);
        }
        data = await response.json();
      } catch (err) {
        // Network or server errors say nothing about the session, so keep
        // the current state.
        console.error(err);
        return;
      }
      if (check !== this.identifyCheck) {
        return;
      }
      this.username = data.username;
      loginStore.isLoggedIn = true;
    },
    onVisibilityChange: function () {
      if (document.visibilityState === 'visible') {
        this.identify();
      }
    },
  },
  watch: {
    '$route.path': function () {
      this.identify();
    },
    $route: function () {
      this.loginInitiateUrl =
        `${import.meta.env.VITE_API_URL}/oauth/initiate?next=` +
        encodeURIComponent(this.$route.fullPath.substr(1));
    },
  },
  created: function () {
    this.identify();
    document.addEventListener('visibilitychange', this.onVisibilityChange);
  },
  beforeUnmount: function () {
    document.removeEventListener('visibilitychange', this.onVisibilityChange);
  },
};
</script>

<style>
html,
body {
  height: 100%;
  background-color: var(--color-page);
  color: var(--color-ink);
}

#app {
  display: flex;
  flex-direction: column;
  min-height: 100vh;
}

/* Every routed page renders as a full-height column (grey canvas + white
   content column); the old padded Bootstrap flow is gone. */
.main-content {
  display: flex;
  flex: 1;
  flex-direction: column;
}
</style>
