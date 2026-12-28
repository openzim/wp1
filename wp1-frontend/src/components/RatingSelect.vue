<!-- Per-project Quality/Importance selects used by the Compare page.
     Auto-emits on change; disabled until a project is chosen. -->
<template>
  <div class="flex flex-wrap items-center gap-3">
    <span class="flex items-center gap-1.5">
      <label :for="qualityId" class="wp1r-microlabel">Quality</label>
      <select
        :id="qualityId"
        :aria-label="qualityAriaLabel"
        :disabled="!projectId"
        @change="onSelectChange()"
        class="wp1r-select h-7 pl-2 disabled:cursor-not-allowed disabled:opacity-50"
        ref="qualitySelect"
      >
        <option
          v-if="categoryLinks.quality"
          value=""
          :selected="effectiveQuality == ''"
        >
          None Selected
        </option>
        <option
          v-for="(item, key) in categoryLinks.quality"
          :value="key"
          v-bind:key="key"
          :selected="effectiveQuality == key"
        >
          {{ item.text ? item.text : item }}
        </option>
      </select>
    </span>
    <span class="flex items-center gap-1.5">
      <label :for="importanceId" class="wp1r-microlabel">Importance</label>
      <select
        :id="importanceId"
        :aria-label="importanceAriaLabel"
        :disabled="!projectId"
        @change="onSelectChange()"
        class="wp1r-select h-7 pl-2 disabled:cursor-not-allowed disabled:opacity-50"
        ref="importanceSelect"
      >
        <option
          v-if="categoryLinks.importance"
          value=""
          :selected="effectiveImportance == ''"
        >
          None Selected
        </option>
        <option
          v-for="(item, key) in categoryLinks.importance"
          :value="key"
          v-bind:key="key"
          :selected="effectiveImportance == key"
        >
          {{ item.text ? item.text : item }}
        </option>
      </select>
    </span>
  </div>
</template>

<script>
export default {
  name: 'rating-select',
  props: [
    'initialQuality',
    'initialImportance',
    'projectId',
    'idPrefix',
    'labelPrefix',
  ],
  data: function () {
    return {
      categoryLinks: {},
    };
  },
  created: function () {
    this.getCategoryLinks();
  },
  computed: {
    selectedQuality: function () {
      return this.initialQuality || '';
    },
    selectedImportance: function () {
      return this.initialImportance || '';
    },
    effectiveQuality: function () {
      return this.effectiveSelection(
        this.categoryLinks.quality,
        this.selectedQuality
      );
    },
    effectiveImportance: function () {
      return this.effectiveSelection(
        this.categoryLinks.importance,
        this.selectedImportance
      );
    },
    qualityId: function () {
      return this.idPrefix ? `${this.idPrefix}-quality` : 'quality-select';
    },
    importanceId: function () {
      return this.idPrefix
        ? `${this.idPrefix}-importance`
        : 'importance-select';
    },
    qualityAriaLabel: function () {
      return this.labelPrefix ? `${this.labelPrefix} Quality` : 'Quality';
    },
    importanceAriaLabel: function () {
      return this.labelPrefix ? `${this.labelPrefix} Importance` : 'Importance';
    },
  },
  watch: {
    projectId: async function () {
      const requestedProjectId = this.projectId;
      await this.getCategoryLinks();
      if (this.projectId !== requestedProjectId) {
        return;
      }
      await this.$nextTick();
      if (this.projectId !== requestedProjectId) {
        return;
      }
      if (this.$refs.qualitySelect && this.$refs.importanceSelect) {
        this.$refs.qualitySelect.value = this.effectiveQuality;
        this.$refs.importanceSelect.value = this.effectiveImportance;
      }
      this.onSelectChange();
    },
    $route: function (to) {
      if (to.path == '/compare') {
        this.categoryLinks = {};
      }
    },
  },
  methods: {
    effectiveSelection: function (optionsMap, selected) {
      if (
        optionsMap &&
        Object.prototype.hasOwnProperty.call(optionsMap, selected)
      ) {
        return selected;
      }
      return '';
    },
    getCategoryLinks: async function () {
      const requestedProjectId = this.projectId;
      if (!requestedProjectId) {
        this.categoryLinks = {};
        return;
      }
      const response = await fetch(
        `${
          import.meta.env.VITE_API_URL
        }/projects/${requestedProjectId}/category_links/sorted`
      );
      // A failed lookup (e.g. an unknown project) has no classes to offer, so
      // the previous project's options must not linger.
      const links = response.ok ? await response.json() : {};
      // The project may have changed while this request was in flight.
      if (this.projectId !== requestedProjectId) {
        return;
      }
      this.categoryLinks = links;
    },
    onSelectChange: function () {
      const quality = this.$refs.qualitySelect.value;
      const importance = this.$refs.importanceSelect.value;

      this.$emit('rating-select', { quality, importance });
    },
  },
};
</script>
