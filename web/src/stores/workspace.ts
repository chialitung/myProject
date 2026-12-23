import { defineStore } from 'pinia';
import type { BootstrapData, ModuleNode, Project, StageNode, Stakeholder, WorkspacePreferences } from '../api/types';

export const useWorkspaceStore = defineStore('workspace', {
  state: () => ({
    project: null as Project | null,
    modules: [] as ModuleNode[],
    stakeholders: [] as Stakeholder[],
    preferences: {} as WorkspacePreferences,
    lastKnownRevision: 0,
    loaded: false,
  }),
  getters: {
    stages: (state): StageNode[] => state.modules.flatMap((m) => m.stages ?? []),
  },
  actions: {
    applyBootstrap(data: BootstrapData, revision?: number) {
      this.project = data.project ?? null;
      this.modules = (data.modules ?? []).map((m) => ({ ...m, stages: Array.isArray(m.stages) ? m.stages : [] }));
      this.stakeholders = Array.isArray(data.stakeholders) ? [...data.stakeholders] : [];
      if (data.preferences) this.preferences = { ...data.preferences };
      const rev = revision ?? data.revision;
      if (typeof rev === 'number' && rev > this.lastKnownRevision) this.lastKnownRevision = rev;
      this.loaded = true;
    },
    applyRevision(revision: number) {
      if (revision > this.lastKnownRevision) this.lastKnownRevision = revision;
    },
  },
});
