# M12 decision on protected connection checks

This amendment replaces only the metadata-only restriction for an explicitly chosen message check. It retains the default, scoped access, existing provider qualification, receipt recovery and all release gates. It does not enable a new model provider.

## Decision and alternatives

A provider can accept chat requests without documenting a free single-model lookup. A model list cannot prove the identity and usage of a particular invocation. Keep the documented free lookup and allow a separately funded, user-confirmed challenge against an already verified binding. A failed lookup must never cause a paid message.

Use the original installed card through HTTP MCP. Bind the choice to its preview and to a separate, one-use operator grant. A fresh challenge uses random synthetic text only. Cap the request at one POST, 64 output tokens and 45 seconds. No tools, project text, custom endpoints, redirects, retries or other model routes are available. A token limit does not bound currency. Refuse incompatible monetary limits. Account for the check separately from tasks and keep unknown charges unknown.

Persist the intent before sending. Verify the actual model, provider request, exact response, usage and response digest. Persist the outcome and metering before a separate save. Revalidate authority and the current binding at save time. Reject reuse across methods. Inspect an unresolved receipt without resending. A successful check grants no execution rights.

## Rotation and rollback

Revoke only a project's registration. Drain its work and prove the original binding fails before replacing it. A different project or user must be denied even with general execution permission. Require fresh proof for the replacement, forbid key aliases and verify that the previous grant cannot dispatch after restart. A new project grant does not cancel the account's key at the provider.

Existing v1 grants stay metadata-only. Leave historical records intact. Stop admitting paid checks and reconcile outstanding operations before rollback. Earlier clients and services must never interpret a new grant as free. Do not delete used grants to clear an unresolved request.

The [release sandbox](runtime-release-sandbox.md) requires live observations for UI-03 and AUTH-06. Local regressions grant no candidate credit, spending permission or release authority.

## PROFILE-ECHO-02 · Request construction for GLM-4.7

This decision replaces the generic message body for one route under PROFILE-CHECK-01. A connection challenge needs a literal reply. Thinking can use part of the 64-token completion budget before the model returns that reply. [Zhipu documents the option](https://docs.bigmodel.cn/cn/guide/capabilities/thinking-mode).

For an authorized `PAID_ECHO`, require protocol `openai-chat`, provider `zhipu`, requested and observed model IDs both `glm-4.7`, and the exact normalized destination `https://open.bigmodel.cn/api/coding/paas/v4/chat/completions` before adding `"thinking":{"type":"disabled"}`. Digest the actual bytes before dispatch. Preserve the generic body for other routes, including aliases. Leave task execution and free queries unchanged.

Keep the original ceiling and require a normal stop and an exact match. A rejected parameter or truncated response cannot trigger a second request. Retain existing grants and histories. Reconcile unresolved checks before rollback without replaying them. No storage migration is required.
