# 1. One specification is one project

**Status:** accepted, 2026-12-22 · **Decided by:** Ken

## Problem

An Arazzo workflow can be imported together with the APIs it calls. Should a workflow and three APIs become one project, four, or something else? The answer also settles what a plan counts, and what a quality trend is a trend *of*.

## Decision

**One OpenAPI or Arazzo specification is one project. A project is that specification and its versions. A specification in any other format is one library item.**

*A project is an API you work on: edit, version, publish. A library item is an API you keep track of: find, compare, lint, export.*

**The line is what Apiome can do with a format, not what the format is.** When Apiome can edit, version, publish, lint and grade a format as fully as it does OpenAPI, that format becomes a project. GraphQL is the likely first. It is a larger change than it looks: who can see it, its rules, its grades, and moving the items people already have.

- A workflow and the three APIs it calls are **four projects**. The workflow is a specification too.
- The quality trend belongs to a project. It means something because every point on it is the same specification.
- A plan counts projects, and library items separately, with the same number of each unless an operator changes it. The Free plan holds **five** of each.
- **Versions are unlimited on every plan.** The trend over many versions is where people see what Apiome is worth.
- A workspace is a team's own set of projects. A company can have several, for example Payments, Orders and Identity.
- Importing a specification that already has a project adds a version to it, not a second project.

## Options not chosen

- **One project for the workflow and its APIs.** It keeps together what was imported together. But one score would stand for four documents, and an API used by two workflows would exist twice.
- **A project for every format.** One home, one word to learn. But a project promises editing and publishing, which Apiome does in depth for OpenAPI; GraphQL, Protobuf and the others would be projects with most of their buttons missing. A library item can still be converted to an OpenAPI project.
- **Library items that use up projects,** as the code counts today. Trying the library would cost a person the thing they came for.

## What it costs

- Two homes, and two words to explain. The screens have to use the two sentences above, or people will ask where their GraphQL API went.
- Unlimited versions can grow without anyone meaning it: a source that changes on every check adds a version each time.
- One import can use four of the five projects on the Free plan. The import has to say so before it starts.
- A workflow and its APIs can be in different workspaces, so the links between projects matter more.

## How hard it is to undo

Hard. Once people have imported their APIs in this shape, another shape means moving their data and their version history.

## What doesn't match yet

- Free allows one project, and the sample uses it; library items use up projects; versions are limited: [#8116](https://github.com/apiome/apiome/issues/8116).
- The API checks no limit, and library items have none: [#8118](https://github.com/apiome/apiome/issues/8118).
- A REST or CLI import of an OpenAPI file that already has a project makes a second one.
- An Arazzo file becomes a project when it is imported from Home or Projects, but a library item when it comes with its API files through the CLI or REST.

## Still open

- Which formats become projects after 1.0, and how the library items people already have move with their history. The database forbids changing one into the other today.
- Does the limit belong to a person or to a workspace?
- Who may see or change the link when a workflow calls an API in another workspace?
