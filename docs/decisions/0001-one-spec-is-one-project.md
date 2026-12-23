# 1. One specification is one project

**Status:** accepted, 2026-12-22 · **Decided by:** Ken

## Problem

An Arazzo workflow can be imported together with the APIs it calls. Should a workflow and three APIs become one project, four, or something else? The answer also settles what a plan counts, and what a quality trend is a trend *of*.

## Decision

**One specification is one project. A project is that specification and its versions.**

- A workflow and the three APIs it calls are **four projects**. The workflow is a specification too.
- The quality trend belongs to a project. It means something because every point on it is the same specification.
- A plan counts projects. The Free plan holds **five**.
- A workspace is a team's own set of projects. A company can have several, for example Payments, Orders and Identity.
- Importing a specification that already has a project adds a version to it, not a second project.

## Options not chosen

- **One project for the workflow and its APIs.** It keeps together what was imported together. But one score would stand for four documents, and an API used by two workflows would exist twice.

## What it costs

- One import can use four of the five projects on the Free plan. The import has to say so before it starts.
- A workflow and its APIs can be in different workspaces, so the links between projects matter more.

## How hard it is to undo

Hard. Once people have imported their APIs in this shape, another shape means moving their data and their version history.

## What doesn't match yet

- Free allows one project, and the sample uses it: [#8116](https://github.com/apiome/apiome/issues/8116).
- An Arazzo file becomes a project when it is imported from Home or Projects, but a library item when it comes with its API files through the CLI or REST.

## Still open

1. Are library items, the home of every format except OpenAPI, specifications in this sense? Do they count toward a plan?
2. Does the limit belong to a person or to a workspace?
3. Who may see or change the link when a workflow calls an API in another workspace?
4. How many versions per project does Free allow?
