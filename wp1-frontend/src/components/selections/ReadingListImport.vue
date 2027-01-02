<template>
  <div>
    <button
      id="toggleReadingLists"
      type="button"
      class="cursor-pointer border-0 bg-transparent p-0 text-[13px] text-accent"
      :aria-expanded="open ? 'true' : 'false'"
      @click="toggle"
    >
      {{ open ? '▾' : '▸' }} Import from a Wikipedia Reading List
    </button>
    <div v-if="open" class="mt-2 flex flex-col gap-2">
      <div v-if="lists && lists.length" class="flex gap-2">
        <select
          id="reading-list-select"
          v-model="selectedId"
          aria-label="Reading List"
          class="wp1r-input h-8 min-w-0 flex-1"
        >
          <option v-for="list in lists" :key="list.id" :value="list.id">
            {{ list.is_default ? 'Default list' : list.name }} ({{ list.size }})
          </option>
        </select>
        <button
          id="importReadingList"
          type="button"
          class="wp1r-btn-secondary h-8 px-3"
          :disabled="busy"
          @click="importList"
        >
          Import
        </button>
      </div>
      <p
        v-if="message"
        id="reading-list-message"
        role="status"
        class="m-0 text-[13px] text-ink-2"
      >
        {{ message }}
      </p>
      <div v-if="needsAccess">
        <button
          id="reauthorize"
          type="button"
          class="wp1r-btn-secondary h-8 px-3"
          @click="signInAgain"
        >
          Sign in again
        </button>
      </div>
    </div>
  </div>
</template>

<script>
// Merges the articles of one of the user's Wikipedia Reading Lists into a
// simple selection's text, given as v-model.
export default {
  name: 'ReadingListImport',
  props: {
    modelValue: { type: String, required: true },
    project: { type: String, required: true },
  },
  emits: ['update:modelValue'],
  data: function () {
    return {
      open: false,
      busy: false,
      lists: null,
      selectedId: null,
      message: '',
      needsAccess: false,
    };
  },
  methods: {
    toggle: function () {
      this.open = !this.open;
      if (this.open && !this.lists) {
        this.loadLists();
      }
    },
    get: async function (path) {
      this.busy = true;
      this.needsAccess = false;
      this.message = 'Loading…';
      try {
        const response = await fetch(
          `${import.meta.env.VITE_API_URL}/reading-lists/${path}`,
          { credentials: 'include' }
        );
        if (response.status === 401 || response.status === 403) {
          this.needsAccess = true;
          this.message =
            "WP1 doesn't have access to your Reading Lists. Sign in again to " +
            'allow it. Unsaved changes on this page will be lost.';
          return null;
        }
        if (!response.ok) {
          throw new Error(`Unexpected status ${response.status}`);
        }
        const data = await response.json();
        this.message = '';
        return data;
      } catch (e) {
        console.error(e);
        this.message = 'Could not load your Reading Lists. Please try again.';
        return null;
      } finally {
        this.busy = false;
      }
    },
    loadLists: async function () {
      const data = await this.get('');
      if (!data) {
        return;
      }
      this.lists = data.lists;
      if (data.lists.length) {
        this.selectedId = data.lists[0].id;
      } else {
        this.message = "You don't have any Reading Lists on Wikipedia yet.";
      }
    },
    importList: async function () {
      const project = this.project;
      const data = await this.get(
        `${this.selectedId}/articles?project=${encodeURIComponent(project)}`
      );
      if (!data) {
        return;
      }
      const lines = this.modelValue.split('\n');
      const present = new Set(
        lines.map((line) => line.trim().replace(/ /g, '_'))
      );
      const added = data.articles.filter((title) => !present.has(title));
      if (added.length) {
        const text = this.modelValue.trimEnd();
        this.$emit(
          'update:modelValue',
          (text ? text + '\n' : '') + added.join('\n')
        );
      }
      const notes = [`Added ${added.length} of ${data.articles.length}.`];
      if (data.skipped) {
        notes.push(`Skipped ${data.skipped} not on ${project}.`);
      }
      this.message = notes.join(' ');
    },
    signInAgain: async function () {
      const api = import.meta.env.VITE_API_URL;
      // Signing in does nothing while there's still a session.
      await fetch(`${api}/oauth/logout`, {
        method: 'POST',
        credentials: 'include',
      });
      window.location.href =
        `${api}/oauth/initiate?next=` +
        encodeURIComponent(this.$route.fullPath.substring(1));
    },
  },
};
</script>
