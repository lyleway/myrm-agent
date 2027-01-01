
import { useEffect, useState } from 'react';
import { toast } from 'sonner';
import {
  bindTopicAgent,
  getChannelTopics,
  listChannelStatuses,
  setChannelDefaultAgent,
  type ChannelStatus,
  type DraftTimeoutAction,
  type IdentityScopeMode,
  type ReplyMode,
  type TopicBinding,
} from '@/services/channels';
import { listAgents, type AgentListItem } from '@/services/agent';
import { getProjects, type Project } from '@/services/projects';
import { filterChannelBindableAgents } from '@/services/channels/channelAgentBinding';
import { resolveTopicWorkspaceDisplayLabel } from './topicWorkspaceLabel';

interface UseChannelRoutingOptions {
  initialLoadError: string;
  topicsLoadError: string;
  agentBoundToast: string;
  agentBindError: string;
  replyModeUpdatedToast: string;
  replyModeError: string;
  draftTimeoutUpdatedToast: string;
  draftTimeoutError: string;
  globalAgentSetToast: string;
  globalAgentError: string;
  workspaceBoundToast: string;
  workspaceBindError: string;
  identityUpdatedToast: string;
  identityError: string;
  identityRevokedToast: string;
  identityRestoredToast: string;
  followUpUpdatedToast: string;
  followUpError: string;
}

export function useChannelRouting(messages: UseChannelRoutingOptions) {
  const [channels, setChannels] = useState<ChannelStatus[]>([]);
  const [selectedChannel, setSelectedChannel] = useState<string | null>(null);
  const [topics, setTopics] = useState<TopicBinding[]>([]);
  const [globalAgentId, setGlobalAgentId] = useState<string | null>(null);
  const [agents, setAgents] = useState<AgentListItem[]>([]);
  const [projects, setProjects] = useState<Project[]>([]);
  const [loadingChannels, setLoadingChannels] = useState(true);
  const [loadingTopics, setLoadingTopics] = useState(false);
  const [saving, setSaving] = useState<string | null>(null);

  const selectedChannelStatus = channels.find((channel) => channel.name === selectedChannel) ?? null;

  useEffect(() => {
    const fetchInitialData = async () => {
      try {
        const [channelsRes, agentsRes, projectsRes] = await Promise.all([
          listChannelStatuses(),
          listAgents(1, 100),
          getProjects(),
        ]);
        const connectedChannels = channelsRes.filter((channel) => channel.connected);
        setChannels(connectedChannels);
        setAgents(agentsRes.items);
        setProjects(projectsRes.filter((project) => project.workspacePath));

        if (connectedChannels.length > 0) {
          setSelectedChannel(connectedChannels[0].name);
        }
      } catch (error) {
        console.error('Failed to fetch initial data:', error);
        toast.error(messages.initialLoadError);
      } finally {
        setLoadingChannels(false);
      }
    };

    void fetchInitialData();
  }, [messages.initialLoadError]);

  useEffect(() => {
    if (!selectedChannel) {
      return;
    }

    const fetchTopics = async () => {
      setLoadingTopics(true);
      try {
        const res = await getChannelTopics(selectedChannel);
        setTopics(res.topics);
        setGlobalAgentId(res.globalAgentId);
      } catch (error) {
        console.error('Failed to fetch topics:', error);
        toast.error(messages.topicsLoadError);
      } finally {
        setLoadingTopics(false);
      }
    };

    void fetchTopics();
  }, [selectedChannel, messages.topicsLoadError]);

  const handleBindTopic = async (topicId: string, agentId: string) => {
    if (!selectedChannel) {
      return;
    }
    setSaving(topicId);
    try {
      const newAgentId = agentId === 'none' ? null : agentId;
      await bindTopicAgent(selectedChannel, topicId, newAgentId);
      setTopics((prev) => prev.map((topic) => (topic.topicId === topicId ? { ...topic, agentId: newAgentId } : topic)));
      toast.success(messages.agentBoundToast);
    } catch (error) {
      console.error('Failed to bind agent:', error);
      toast.error(messages.agentBindError);
    } finally {
      setSaving(null);
    }
  };

  const handleSetReplyMode = async (topicId: string, mode: ReplyMode) => {
    if (!selectedChannel) {
      return;
    }
    setSaving(topicId);
    try {
      const topic = topics.find((item) => item.topicId === topicId);
      await bindTopicAgent(
        selectedChannel,
        topicId,
        topic?.agentId ?? null,
        mode,
        topic?.draftTimeoutMinutes,
        topic?.draftTimeoutAction,
      );
      setTopics((prev) => prev.map((item) => (item.topicId === topicId ? { ...item, replyMode: mode } : item)));
      toast.success(messages.replyModeUpdatedToast);
    } catch (error) {
      console.error('Failed to set reply mode:', error);
      toast.error(messages.replyModeError);
    } finally {
      setSaving(null);
    }
  };

  const handleSetDraftTimeout = async (topicId: string, minutes: number, action: DraftTimeoutAction) => {
    if (!selectedChannel) {
      return;
    }
    setSaving(topicId);
    try {
      const topic = topics.find((item) => item.topicId === topicId);
      await bindTopicAgent(selectedChannel, topicId, topic?.agentId ?? null, topic?.replyMode, minutes, action);
      setTopics((prev) =>
        prev.map((item) =>
          item.topicId === topicId ? { ...item, draftTimeoutMinutes: minutes, draftTimeoutAction: action } : item,
        ),
      );
      toast.success(messages.draftTimeoutUpdatedToast);
    } catch (error) {
      console.error('Failed to set draft timeout:', error);
      toast.error(messages.draftTimeoutError);
    } finally {
      setSaving(null);
    }
  };

  const handleSetGlobalAgent = async (agentId: string) => {
    if (!selectedChannel) {
      return;
    }
    setSaving('global');
    try {
      const newAgentId = agentId === 'none' ? null : agentId;
      await setChannelDefaultAgent(selectedChannel, newAgentId);
      setGlobalAgentId(newAgentId);
      toast.success(messages.globalAgentSetToast);
    } catch (error) {
      console.error('Failed to set global agent:', error);
      toast.error(messages.globalAgentError);
    } finally {
      setSaving(null);
    }
  };

  const handleBindTopicWorkspace = async (topicId: string, projectId: string | null) => {
    if (!selectedChannel) {
      return;
    }
    setSaving(topicId);
    try {
      const topic = topics.find((item) => item.topicId === topicId);
      await bindTopicAgent(
        selectedChannel,
        topicId,
        topic?.agentId ?? null,
        topic?.replyMode,
        topic?.draftTimeoutMinutes,
        topic?.draftTimeoutAction,
        { projectId },
      );
      setTopics((prev) =>
        prev.map((item) =>
          item.topicId === topicId
            ? {
                ...item,
                projectId,
                authorizedPath: null,
                workspaceLabel: resolveTopicWorkspaceDisplayLabel(
                  { projectId, authorizedPath: null, workspaceLabel: null },
                  projects,
                ),
              }
            : item,
        ),
      );
      toast.success(messages.workspaceBoundToast);
    } catch (error) {
      console.error('Failed to bind workspace:', error);
      toast.error(messages.workspaceBindError);
    } finally {
      setSaving(null);
    }
  };

  const handleSetIdentity = async (topicId: string, name: string | null, scope: IdentityScopeMode) => {
    if (!selectedChannel) {
      return;
    }
    setSaving(topicId);
    try {
      const topic = topics.find((item) => item.topicId === topicId);
      // Preserve the current frozen state: renaming or switching scope must
      // never silently unfreeze an identity; only the restore action does.
      const keepRevoked = topic?.identityRevoked ?? false;
      await bindTopicAgent(
        selectedChannel,
        topicId,
        topic?.agentId ?? null,
        topic?.replyMode,
        topic?.draftTimeoutMinutes,
        topic?.draftTimeoutAction,
        undefined,
        { identityName: name, identityScope: scope, identityRevoked: keepRevoked },
      );
      setTopics((prev) =>
        prev.map((item) =>
          item.topicId === topicId
            ? { ...item, identityName: name, identityScope: scope, identityRevoked: keepRevoked }
            : item,
        ),
      );
      toast.success(messages.identityUpdatedToast);
    } catch (error) {
      console.error('Failed to set identity:', error);
      toast.error(messages.identityError);
    } finally {
      setSaving(null);
    }
  };

  const handleRevokeIdentity = async (topicId: string, revoked: boolean) => {
    if (!selectedChannel) {
      return;
    }
    setSaving(topicId);
    try {
      const topic = topics.find((item) => item.topicId === topicId);
      await bindTopicAgent(
        selectedChannel,
        topicId,
        topic?.agentId ?? null,
        topic?.replyMode,
        topic?.draftTimeoutMinutes,
        topic?.draftTimeoutAction,
        undefined,
        { identityRevoked: revoked },
      );
      setTopics((prev) =>
        prev.map((item) => (item.topicId === topicId ? { ...item, identityRevoked: revoked } : item)),
      );
      toast.success(revoked ? messages.identityRevokedToast : messages.identityRestoredToast);
    } catch (error) {
      console.error('Failed to update identity revocation:', error);
      toast.error(messages.identityError);
    } finally {
      setSaving(null);
    }
  };

  const handleSetFollowUp = async (topicId: string, completionReceipts: boolean, stallNudge: boolean) => {
    if (!selectedChannel) {
      return;
    }
    setSaving(topicId);
    try {
      const topic = topics.find((item) => item.topicId === topicId);
      await bindTopicAgent(
        selectedChannel,
        topicId,
        topic?.agentId ?? null,
        topic?.replyMode,
        topic?.draftTimeoutMinutes,
        topic?.draftTimeoutAction,
        undefined,
        undefined,
        { completionReceipts, stallNudge },
      );
      setTopics((prev) =>
        prev.map((item) => (item.topicId === topicId ? { ...item, completionReceipts, stallNudge } : item)),
      );
      toast.success(messages.followUpUpdatedToast);
    } catch (error) {
      console.error('Failed to set follow-up policy:', error);
      toast.error(messages.followUpError);
    } finally {
      setSaving(null);
    }
  };

  return {
    agents,
    channelBindableAgents: filterChannelBindableAgents(agents),
    channels,
    globalAgentId,
    handleBindTopic,
    handleBindTopicWorkspace,
    handleSetDraftTimeout,
    handleSetGlobalAgent,
    handleSetIdentity,
    handleRevokeIdentity,
    handleSetFollowUp,
    handleSetReplyMode,
    loadingChannels,
    loadingTopics,
    saving,
    selectedChannel,
    selectedChannelStatus,
    setSelectedChannel,
    topics,
    workspaceProjects: projects,
  };
}
