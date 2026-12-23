# 2. MCP is read-only

**Status:** accepted, 2026-12-23 · **Decided by:** Ken

## Problem

Agents reach Apiome through MCP. Should they only read, or also act: start a test run, record a deployment, import an API?

## Decision

**MCP only reads. No exceptions, and no switches that make one. Anything that writes goes through the REST service.**

- **MCP can report what Apiome knows,** verdicts included: a contract's last result, whether a version can be deployed and, after 1.0, an API's score.
- **This covers Agent access too,** where an agent calls a customer's *own* API through Apiome's MCP endpoint. It can call read operations only. The harm would be done to the customer's system instead of Apiome's, by the same bot with the same valid key.
- **An agent never imports an API through MCP.** It can say what it couldn't resolve; a person decides what to do.
- **The owner of a key answers for what is done with it.** An agent that holds a REST key can write. So give an agent an MCP key and no other.
- **A reference resolves, or it is unresolved.** Apiome doesn't call an API "missing" or "not found" when it can't match one: a typing mistake or a changed name looks the same. OpenAPI and Arazzo work by resolving references, and Apiome uses their word.

## Why

Someone connects Apiome's MCP server to a chat bot. Someone else talks the bot into doing harm. The request arrives with a valid key, so Apiome has no way to tell it from an honest one, and has to obey. If MCP can only read, there is nothing harmful to obey: nobody can be talked into a change that no tool can make.

This is not expected to change, even when a customer asks for it.

Someone who hosts Apiome themselves may change their own copy: the license (Apache 2.0) lets them, and the risk is theirs. That change stays in their copy and never comes into `main`.

## Options not chosen

- **Writes that are off until a workspace allows them,** as two tools had. They were well guarded. But everyone who reviews Apiome's security would have to read the exceptions, and each new one would be easier to add than the last.

## What it costs

- Agent access is worth less to a customer who wants an agent to place an order, not just look one up. That customer calls their API directly.
- Apiome goes by the method: it can't tell that an API's `GET` changes something.
- Two working tools go. An agent can still check a request against a contract; it can't store a run or record a deployment.
- Reading isn't harmless either: a bot can be talked into repeating what its key can see. A key should see no more than its bot's users may.
- Someone who wants an agent to act has to give it a REST key, and answer for it.

## How hard it is to undo

Easy in one direction only. Adding a tool that writes breaks nobody's work, but it breaks this promise. Removing one after 1.0 breaks both.

## What doesn't match yet

- `contract_run_start` and `pact.record_deployment`: [#8127](https://github.com/apiome/apiome/issues/8127).
- Agent access lets someone switch a write operation on: [#8129](https://github.com/apiome/apiome/issues/8129).
- Tickets planned for after 1.0 that expect agents to write: [#5718](https://github.com/apiome/apiome/issues/5718), [#5841](https://github.com/apiome/apiome/issues/5841), and the write parts of [#5838](https://github.com/apiome/apiome/issues/5838) and [#5849](https://github.com/apiome/apiome/issues/5849). They change or go before that release is planned.
