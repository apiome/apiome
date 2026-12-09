/**
 * Catalog format / protocol / source-material registry (MFI-23.5, #4014).
 *
 * The headline metadata a catalog item carries off its latest imported revision (MFI-7.1/7.2) is
 * its **source format** (e.g. `openapi-3.1`, `grpc`, `graphql`), its **protocol / paradigm** (the
 * canonical `ApiParadigm`: REST / RPC / event / graph / data-schema / agent) and the **source
 * material** it came from (an uploaded file, a URL, pasted text, a live discovery endpoint, or a
 * catalog connector sync).
 *
 * This module is the single, data-driven lookup behind the catalog pills — modeled on
 * `project-domain-categories.ts`: a flat registry of entries plus pure resolver functions, so the
 * pill components (`FormatPill`, `ProtocolPill`, `SourceBadge`) stay presentational and the
 * format→icon/colour mapping can be unit-tested without rendering. Every resolver degrades
 * gracefully: an unknown-but-present format resolves to a neutral pill (never throws, never an empty
 * gap), and absent data resolves to `undefined` so a consumer can render nothing.
 *
 * No React here — only data + lucide icon references — so the registry is a plain importable map.
 */

import {
  FileJson,
  FileCode,
  Network,
  Share2,
  Radio,
  Database,
  Hammer,
  FileText,
  BookMarked,
  Binary,
  Braces,
  Cloud,
  Bot,
  BotMessageSquare,
  Workflow,
  Upload,
  Link2,
  ClipboardPaste,
  Radar,
  HeartPulse,
  Landmark,
  CreditCard,
  Server,
  Zap,
  TrendingUp,
  Boxes,
  Box,
  Waypoints,
  Route,
  Component,
  Plug,
  Globe,
  Building2,
  Cpu,
  Antenna,
  Truck,
  Sparkles,
  MessageSquare,
  Rows3,
  Send,
  ListOrdered,
  ShieldCheck,
  type LucideIcon,
  Factory,
  RadioTower,
  Lightbulb,
  Monitor,
} from 'lucide-react';

/**
 * The fixed palette a pill can be tinted with. Centralising the colour here (rather than letting
 * each registry entry carry raw Tailwind literals) keeps the pills visually consistent and means a
 * new format only has to name a tone, not invent a colour. Each value is the full light+dark
 * `bg`/`text` class set for a pill.
 */
export type CatalogPillTone =
  | 'sky'
  | 'emerald'
  | 'violet'
  | 'pink'
  | 'orange'
  | 'slate'
  | 'amber'
  | 'red'
  | 'blue'
  | 'cyan'
  | 'indigo'
  | 'teal'
  | 'lime'
  | 'stone'
  | 'neutral';

/**
 * The `.fmt--*` class that paints one tone as a **fixed** hue (HIVE-2.4, #5283).
 *
 * `CATALOG_PILL_TONE_CLASS` below tints with the theme, which is right for the protocol pill and
 * the source badge — they describe a *property*, and a property may sit quietly. A format is an
 * identity: someone learns the AsyncAPI violet once and should not relearn it per theme. So the
 * format pill paints from these classes, whose hues are frozen in `globals.css`.
 *
 * @param tone The registry tone, or `undefined` for an unrecognised format.
 * @returns The `.fmt--*` class name; `fmt--neutral` when the tone is absent.
 */
export function catalogFormatHueClass(tone: CatalogPillTone | undefined): string {
  return `fmt--${tone ?? 'neutral'}`;
}

/** Light+dark pill classes per tone. The neutral tone is the unknown-format fallback. */
export const CATALOG_PILL_TONE_CLASS: Readonly<Record<CatalogPillTone, string>> = {
  sky: 'bg-sky-100 text-sky-800 dark:bg-sky-900/40 dark:text-sky-300',
  emerald: 'bg-emerald-100 text-emerald-800 dark:bg-emerald-900/40 dark:text-emerald-300',
  violet: 'bg-violet-100 text-violet-800 dark:bg-violet-900/40 dark:text-violet-300',
  pink: 'bg-pink-100 text-pink-800 dark:bg-pink-900/40 dark:text-pink-300',
  orange: 'bg-orange-100 text-orange-800 dark:bg-orange-900/40 dark:text-orange-300',
  slate: 'bg-slate-100 text-slate-800 dark:bg-slate-800/60 dark:text-slate-300',
  amber: 'bg-amber-100 text-amber-800 dark:bg-amber-900/40 dark:text-amber-300',
  red: 'bg-red-100 text-red-800 dark:bg-red-900/40 dark:text-red-300',
  blue: 'bg-blue-100 text-blue-800 dark:bg-blue-900/40 dark:text-blue-300',
  cyan: 'bg-cyan-100 text-cyan-800 dark:bg-cyan-900/40 dark:text-cyan-300',
  indigo: 'bg-indigo-100 text-indigo-800 dark:bg-indigo-900/40 dark:text-indigo-300',
  teal: 'bg-teal-100 text-teal-800 dark:bg-teal-900/40 dark:text-teal-300',
  lime: 'bg-lime-100 text-lime-800 dark:bg-lime-900/40 dark:text-lime-300',
  stone: 'bg-stone-100 text-stone-800 dark:bg-stone-800/60 dark:text-stone-300',
  neutral: 'bg-gray-100 text-gray-700 dark:bg-gray-700/60 dark:text-gray-300',
};

/** Normalise a raw token to a comparison key: lower-case, alphanumerics only (drops version/spacing). */
function normalizeToken(value: string): string {
  return value.toLowerCase().replace(/[^a-z0-9]/g, '');
}

// ==================== Format traits: data type & typical source ====================

/**
 * What a format's documents actually *describe* (CATP-1.1) — the "data type" half of the trait
 * pills the supported-formats gallery shows beside each format's name.
 *
 * This is deliberately finer-grained than {@link CatalogProtocol}, the canonical `ApiParadigm` a
 * catalog *item* carries. A paradigm answers "what kind of API is this?" for something already
 * imported; a trait answers "what would I be importing?" for a format nobody has imported yet —
 * and there the difference between a Postman collection (captured **requests**), a Kong config
 * (**routes** with no schemas) and an OpenAPI document (a **REST** contract) is the whole point,
 * even though all three are `rest` paradigm.
 */
export type CatalogFormatDataType =
  | 'rest'
  | 'rpc'
  | 'graph'
  | 'events'
  | 'schema'
  | 'messages'
  | 'records'
  | 'workflow'
  | 'tools'
  | 'requests'
  | 'routes';

/**
 * Where APIs in a format typically *come from* — the "typical source" half of the trait pills.
 *
 * Not the provenance of one import (that is {@link CatalogSource}: a file, a URL, a paste). This is
 * the ecosystem the format belongs to, so a reader scanning the gallery can see that COBOL
 * copybooks and z/OS Connect are the mainframe corner, that HL7 v2 and FHIR are the healthcare one,
 * and that they are looking at the right list before they open the importer.
 */
export type CatalogFormatOrigin =
  | 'web'
  | 'cloud'
  | 'enterprise'
  | 'mainframe'
  | 'systems'
  | 'data'
  | 'healthcare'
  | 'finance'
  | 'b2b'
  | 'telecom'
  | 'ai';

/** Display metadata for one trait value: a short pill label, its icon, and the sentence behind it. */
export interface CatalogFormatTraitMeta {
  /** The pill's text. Kept to one short word — two trait pills share a chip with a format name. */
  label: string;
  /** The lucide icon shown in the pill. */
  icon: LucideIcon;
  /** The full sentence, used as the pill's tooltip and accessible name. */
  description: string;
}

/** Per-data-type label, icon and tooltip. */
export const CATALOG_FORMAT_DATA_TYPES: Readonly<
  Record<CatalogFormatDataType, CatalogFormatTraitMeta>
> = {
  rest: { label: 'REST', icon: Network, description: 'Resource-oriented HTTP API contract' },
  rpc: { label: 'RPC', icon: Workflow, description: 'Remote-procedure interface — typed services and methods' },
  graph: { label: 'Graph', icon: Share2, description: 'Graph query schema — one endpoint over a typed graph' },
  events: { label: 'Events', icon: Radio, description: 'Event-driven messages over channels or topics' },
  schema: { label: 'Schema', icon: Braces, description: 'Data types and structures, not endpoints' },
  messages: { label: 'Messages', icon: MessageSquare, description: 'Industry message formats exchanged between parties' },
  records: { label: 'Records', icon: Rows3, description: 'Fixed-layout record definitions' },
  workflow: { label: 'Workflow', icon: ListOrdered, description: 'A sequence of calls across existing APIs' },
  tools: { label: 'Tools', icon: Bot, description: 'Tool and function surfaces an AI agent can call' },
  requests: { label: 'Requests', icon: Send, description: 'Captured example requests — the surface is inferred' },
  routes: { label: 'Routes', icon: Waypoints, description: 'Gateway routes without request or response schemas' },
};

/** Per-origin label, icon and tooltip. */
export const CATALOG_FORMAT_ORIGINS: Readonly<
  Record<CatalogFormatOrigin, CatalogFormatTraitMeta>
> = {
  web: { label: 'Web', icon: Globe, description: 'Web and public HTTP APIs' },
  cloud: { label: 'Cloud', icon: Cloud, description: 'Cloud-native platforms and microservices' },
  enterprise: { label: 'Enterprise', icon: Building2, description: 'Enterprise SOA and middleware estates' },
  mainframe: { label: 'Mainframe', icon: Server, description: 'Mainframe and legacy core systems' },
  systems: { label: 'Systems', icon: Cpu, description: 'Systems, embedded and high-performance runtimes' },
  data: { label: 'Data', icon: Database, description: 'Data platforms, pipelines and streaming' },
  healthcare: { label: 'Healthcare', icon: HeartPulse, description: 'Healthcare and clinical systems' },
  finance: { label: 'Finance', icon: Landmark, description: 'Banking, payments and trading systems' },
  b2b: { label: 'B2B', icon: Truck, description: 'B2B / EDI trading-partner exchanges' },
  telecom: { label: 'Telecom', icon: Antenna, description: 'Telecom, networking and protocol stacks' },
  ai: { label: 'AI', icon: Sparkles, description: 'AI agent and LLM tooling' },
};

// ==================== Formats ====================

/** A single registered import format (icon + tone + display label). */
export interface CatalogFormat {
  /** Canonical id (lower-case, alphanumeric) used as the registry key. */
  id: string;
  /** Human-friendly display label (e.g. `OpenAPI`, `gRPC`). */
  label: string;
  /** The lucide icon shown in the pill. */
  icon: LucideIcon;
  /** The pill tint. */
  tone: CatalogPillTone;
  /**
   * What documents in this format describe — see {@link CatalogFormatDataType}. Shown as the first
   * trait pill in the supported-formats gallery. Required: a format nobody can classify is a format
   * nobody can place, and leaving it optional is how the gallery would quietly grow blank corners.
   */
  dataType: CatalogFormatDataType;
  /**
   * The ecosystem APIs in this format typically come from — see {@link CatalogFormatOrigin}. Shown
   * as the second trait pill.
   */
  origin: CatalogFormatOrigin;
  /**
   * Extra normalised aliases that also resolve to this entry (the canonical `id` is always matched
   * without being repeated here). Versioned/spelled variants (e.g. `openapi30`, `protobuf`).
   */
  aliases?: readonly string[];
  /**
   * One-line description of the format, shown in the catalog's supported-formats gallery
   * (MFI-23.12). Optional so a bare pill entry can omit it.
   */
  description?: string;
  /**
   * `true` for the two *native* / publishable formats (OpenAPI, Swagger) that flow to **Projects**.
   * Every other entry is an **alternative** format that lands in the **Catalog** — see
   * {@link ALTERNATIVE_CATALOG_FORMATS}. Absent means alternative.
   */
  native?: boolean;
  /**
   * `true` when the format can actually be **imported into the catalog today** — i.e. a
 * server-registered import-source adapter can parse it, so the catalog store-raw flow (MFI-23.7)
 * can persist it *unconverted* and convert it later. In practice this is gRPC/Protobuf, GraphQL,
 * AsyncAPI, Thrift, Connect RPC, FlatBuffers, Cap'n Proto and WSDL (OpenAPI/Swagger are native → Projects).
   *
   * The remaining entries are **recognized but not yet importable** — the registry knows the format
   * (so a pill renders and the gallery can list it) but no adapter exists to bring it into the
   * catalog yet. Keeping them here, clearly flagged, is deliberate: the gallery shows what's
   * supported *now* separately from what's on the roadmap, instead of over-promising. Absent means
   * not importable.
   */
  importable?: boolean;
}

/**
 * The known import formats. Drawn from the formats the import adapters declare, the `ApiParadigm`
 * doc comments, and the sample specs shipped under `examples/` (MFI-23.12): the native REST formats
 * OpenAPI/Swagger flow to Projects, while every *alternative* format (gRPC, GraphQL, AsyncAPI,
 * Avro, Protobuf, FHIR, HL7 v2, EDI X12, ISO 20022/8583, FIX, Cap'n Proto, FlatBuffers, ASN.1,
 * COBOL copybooks, …) is catalogued. New formats append here; unknown formats fall back to a
 * neutral pill via {@link resolveCatalogFormat}.
 */
export const CATALOG_FORMATS: readonly CatalogFormat[] = [
  // ---- Native / publishable (Projects) ----
  { id: 'openapi', label: 'OpenAPI', icon: FileJson, tone: 'sky', dataType: 'rest', origin: 'web', native: true, importable: true, aliases: ['openapi30', 'openapi31', 'openapi32', 'oas', 'oas3'], description: 'OpenAPI 3.x REST API description.' },
  { id: 'swagger', label: 'Swagger', icon: FileJson, tone: 'teal', dataType: 'rest', origin: 'web', native: true, importable: true, aliases: ['swagger20', 'oas2'], description: 'Swagger 2.0 REST API description.' },

  // ---- RPC ----
  { id: 'grpc', label: 'gRPC', icon: Network, tone: 'emerald', dataType: 'rpc', origin: 'cloud', importable: true, aliases: ['protobufservice'], description: 'gRPC service defined in Protocol Buffers.' },
  { id: 'protobuf', label: 'Protobuf', icon: Binary, tone: 'teal', dataType: 'schema', origin: 'cloud', importable: true, aliases: ['proto', 'proto3'], description: 'Protocol Buffers messages (.proto).' },
  { id: 'thrift', label: 'Thrift', icon: Network, tone: 'lime', dataType: 'rpc', origin: 'data', importable: true, description: 'Apache Thrift IDL services & structs.' },
  { id: 'ros2', label: 'ROS 2 interfaces', icon: Bot, tone: 'teal', dataType: 'rpc', origin: 'systems', importable: true, aliases: ['ros2-interface', 'rosidl'], description: 'ROS 2 .msg / .srv / .action interfaces or an interface package — messages as types, services as request/response operations, actions as a goal operation plus a feedback channel.' },
  { id: 'connectrpc', label: 'Connect', icon: Network, tone: 'emerald', dataType: 'rpc', origin: 'web', importable: true, aliases: ['connect'], description: 'Connect RPC (Protobuf-based) services.' },
  { id: 'capnproto', label: "Cap'n Proto", icon: Zap, tone: 'lime', dataType: 'rpc', origin: 'systems', importable: true, aliases: ['capnp'], description: "Cap'n Proto schema & RPC interfaces." },
  { id: 'wit', label: 'WIT (WebAssembly)', icon: Component, tone: 'violet', dataType: 'rpc', origin: 'systems', importable: true, description: 'WebAssembly Component Model WIT package — worlds, interfaces & typed functions.' },
  { id: 'flatbuffers', label: 'FlatBuffers', icon: Boxes, tone: 'teal', dataType: 'schema', origin: 'systems', importable: true, aliases: ['fbs'], description: 'FlatBuffers serialization schema (.fbs).' },
  { id: 'corbaidl', label: 'CORBA IDL', icon: Network, tone: 'red', dataType: 'rpc', origin: 'enterprise', importable: true, aliases: ['corba', 'idl'], description: 'CORBA interface definition language.' },
  { id: 'oncrpc', label: 'ONC RPC', icon: Network, tone: 'slate', dataType: 'rpc', origin: 'systems', importable: true, aliases: ['sunrpc', 'rpcgen', 'xdr'], description: 'ONC/Sun RPC (XDR) interface definition.' },
  { id: 'xmlrpc', label: 'XML-RPC', icon: FileCode, tone: 'stone', dataType: 'rpc', origin: 'web', importable: true, aliases: ['xml-rpc'], description: 'XML-RPC method interface.' },
  { id: 'openrpc', label: 'OpenRPC', icon: Workflow, tone: 'blue', dataType: 'rpc', origin: 'web', importable: true, aliases: ['jsonrpc'], description: 'OpenRPC JSON-RPC 2.0 service description.' },

  // ---- Graph ----
  { id: 'graphql', label: 'GraphQL', icon: Share2, tone: 'pink', dataType: 'graph', origin: 'web', importable: true, aliases: ['gql', 'sdl'], description: 'GraphQL schema (SDL) or introspection.' },

  // ---- Event ----
  { id: 'asyncapi', label: 'AsyncAPI', icon: Radio, tone: 'violet', dataType: 'events', origin: 'cloud', importable: true, aliases: ['async'], description: 'Event-driven API (AsyncAPI 2.x/3.x).' },
  { id: 'cloudevents', label: 'CloudEvents', icon: Cloud, tone: 'sky', dataType: 'events', origin: 'cloud', importable: true, aliases: ['cloud-events'], description: 'CloudEvents 1.0 structured-mode event envelope.' },
  { id: 'xregistry', label: 'CNCF xRegistry', icon: Cloud, tone: 'sky', dataType: 'events', origin: 'cloud', importable: true, aliases: ['cloudevents-registry'], description: 'CNCF xRegistry document — CloudEvents schema groups, message definitions and endpoints (MQTT, AMQP, Kafka, NATS, HTTP).' },
  { id: 'sparkplug', label: 'MQTT Sparkplug B', icon: RadioTower, tone: 'amber', dataType: 'events', origin: 'systems', importable: true, aliases: ['sparkplug-b'], description: 'MQTT Sparkplug B payloads or topic namespace — topics as MQTT channels, metrics as the message schema with datatypes and aliases.' },

  // ---- REST (non-OpenAPI) ----
  { id: 'raml', label: 'RAML', icon: BookMarked, tone: 'red', dataType: 'rest', origin: 'web', importable: true, description: 'RAML 1.0 REST API definition.' },
  { id: 'postman', label: 'Postman', icon: FileJson, tone: 'orange', dataType: 'requests', origin: 'web', importable: true, aliases: ['postmancollection'], description: 'Postman v2.1 request collection.' },
  { id: 'hoppscotch', label: 'Hoppscotch', icon: FileJson, tone: 'orange', dataType: 'requests', origin: 'web', importable: true, aliases: ['hoppscotch-collection'], description: 'Hoppscotch collection export, with its environments — folders as operation groups, requests as operations with inferred body schemas (inferred surface).' },
  { id: 'thunder-client', label: 'Thunder Client', icon: FileJson, tone: 'orange', dataType: 'requests', origin: 'web', importable: true, aliases: ['thunder-collection'], description: 'Thunder Client (VS Code) collection export, with its environments — folders as operation groups, requests as operations with inferred body schemas (inferred surface).' },
  { id: 'soapui', label: 'SoapUI / ReadyAPI', icon: FileCode, tone: 'orange', dataType: 'requests', origin: 'enterprise', importable: true, aliases: ['readyapi', 'soapui-project'], description: 'SoapUI or ReadyAPI project XML — WSDL interfaces through the WSDL adapter, REST interfaces as inferred operations, test suites kept as declared test intent.' },
  { id: 'bruno', label: 'Bruno', icon: FileCode, tone: 'orange', dataType: 'requests', origin: 'web', importable: true, aliases: ['bruno-collection'], description: 'Bruno collection folder (bruno.json + .bru files), as an archive or from git — folders as operation groups, requests as operations with inferred body schemas, environment variables as server variables (inferred surface).' },
  { id: 'insomnia', label: 'Insomnia', icon: FileJson, tone: 'orange', dataType: 'requests', origin: 'web', importable: true, aliases: ['insomnia-export'], description: 'Insomnia v4 (JSON) or v5 (YAML) export, with its environments — folders as operation groups, requests as operations with inferred body schemas, environment variables as server variables (inferred surface).' },
  { id: 'har', label: 'HAR (inferred)', icon: FileJson, tone: 'orange', dataType: 'requests', origin: 'web', importable: true, description: 'HAR capture from browser devtools or a debugging proxy — repeated calls as parameterized operations with schemas inferred from the traffic; assets and analytics left out, one catalog item per host (inferred surface).' },
  { id: 'http-file', label: 'HTTP Request File', icon: FileCode, tone: 'orange', dataType: 'requests', origin: 'web', importable: true, aliases: ['httpfile', 'http', 'rest', 'curl'], description: 'VS Code / JetBrains .http/.rest request file or cURL paste (inferred surface).' },
  { id: 'kong', label: 'Kong Declarative Config', icon: Waypoints, tone: 'emerald', dataType: 'routes', origin: 'cloud', importable: true, aliases: ['kong-declarative'], description: 'Kong declarative (deck) gateway config — routes without schemas, staged non-publishable.' },
  { id: 'gateway-api', label: 'Gateway API HTTPRoute', icon: Route, tone: 'blue', dataType: 'routes', origin: 'cloud', importable: true, aliases: ['httproute', 'gatewayapi'], description: 'Kubernetes Gateway API HTTPRoute manifests — routes without schemas, staged non-publishable.' },
  { id: 'odata', label: 'OData', icon: Database, tone: 'orange', dataType: 'rest', origin: 'enterprise', importable: true, aliases: ['edmx'], description: 'OData EDMX / CSDL service metadata.' },
  { id: 'wsdl', label: 'WSDL', icon: FileCode, tone: 'slate', dataType: 'rpc', origin: 'enterprise', importable: true, aliases: ['soap'], description: 'SOAP web service description (WSDL).' },
  { id: 'wadl', label: 'WADL', icon: FileCode, tone: 'slate', dataType: 'rest', origin: 'enterprise', importable: true, aliases: ['restdescription'], description: 'WADL REST resource description.' },
  { id: 'discovery', label: 'Google Discovery', icon: Radar, tone: 'blue', dataType: 'rest', origin: 'web', importable: true, aliases: ['google-discovery', 'googlediscovery'], description: 'Google API Discovery rest description.' },
  { id: 'apiblueprint', label: 'API Blueprint', icon: FileText, tone: 'blue', dataType: 'rest', origin: 'web', importable: true, aliases: ['blueprint', 'apib'], description: 'API Blueprint 1A markdown API description.' },
  { id: 'smithy', label: 'Smithy', icon: Hammer, tone: 'amber', dataType: 'rest', origin: 'cloud', importable: true, description: 'Smithy 2.x service / protocol model.' },
  { id: 'typespec', label: 'TypeSpec', icon: FileCode, tone: 'cyan', dataType: 'rest', origin: 'cloud', importable: true, aliases: ['tsp', 'cadl'], description: 'Microsoft TypeSpec API definition.' },

  // ---- Workflows ----
  { id: 'arazzo', label: 'Arazzo', icon: Workflow, tone: 'violet', dataType: 'workflow', origin: 'web', importable: true, aliases: ['workflows'], description: 'Arazzo 1.0.x / 1.1.x API workflow description.' },

  // ---- Agent ----
  { id: 'llm-tools', label: 'LLM Tools', icon: Bot, tone: 'amber', dataType: 'tools', origin: 'ai', importable: true, aliases: ['llmtools', 'function-calling', 'openai-tools', 'anthropic-tools'], description: 'OpenAI / Anthropic / bare LLM tool or function-calling schema bundle.' },
  { id: 'a2a', label: 'A2A Agent Card', icon: BotMessageSquare, tone: 'amber', dataType: 'tools', origin: 'ai', importable: true, aliases: ['agent-card', 'agent2agent', 'a2a-agent-card'], description: 'A2A (Agent2Agent) Agent Card — an agent’s skills, tags, modes and security schemes, from a file or its /.well-known/agent-card.json.' },
  { id: 'acp', label: 'ACP Agent Manifest', icon: Bot, tone: 'amber', dataType: 'tools', origin: 'ai', importable: true, aliases: ['agent-communication-protocol', 'acp-agents', 'beeai'], description: 'ACP (Agent Communication Protocol) agent manifest or GET /agents listing — agents, capabilities, content types, tags and domains.' },
  { id: 'agents-manifest', label: 'Agentic-web Site Manifest', icon: Globe, tone: 'amber', dataType: 'tools', origin: 'ai', importable: true, aliases: ['agentsmanifest', 'agents-json', 'agents-txt', 'agent-json', 'awp', 'agent-web-protocol', 'llms-txt'], description: 'A site’s agentic-web manifest — agents.json, agent.json (Agent Web Protocol), agents.txt or llms.txt — the agent protocols and endpoints it declares, and the A2A / ACP / MCP descriptors to discover next.' },
  { id: 'mcp', label: 'MCP Server Manifest', icon: Plug, tone: 'violet', dataType: 'tools', origin: 'ai', importable: true, aliases: ['mcp-manifest', 'modelcontextprotocol', 'model-context-protocol'], description: 'Static Model Context Protocol server descriptor — tools, resources, templates and prompts, catalogued without probing the server.' },

  // ---- Data schema ----
  { id: 'jsonschema', label: 'JSON Schema', icon: Braces, tone: 'indigo', dataType: 'schema', origin: 'web', importable: true, aliases: ['json'], description: 'JSON Schema type definitions.' },
  { id: 'k8s-crd', label: 'Kubernetes CRD', icon: Box, tone: 'blue', dataType: 'schema', origin: 'cloud', importable: true, aliases: ['kubernetes-crd', 'crd', 'k8scrd'], description: 'Kubernetes CustomResourceDefinition structural schema.' },
  { id: 'avro', label: 'Avro', icon: Binary, tone: 'cyan', dataType: 'schema', origin: 'data', importable: true, aliases: ['avsc'], description: 'Apache Avro record schema (.avsc).' },
  { id: 'jtd', label: 'JSON Type Definition', icon: Braces, tone: 'indigo', dataType: 'schema', origin: 'web', importable: true, aliases: ['jsontypedefinition', 'rfc8927'], description: 'JSON Type Definition (RFC 8927).' },
  { id: 'xsd', label: 'XSD', icon: FileCode, tone: 'stone', dataType: 'schema', origin: 'enterprise', importable: true, aliases: ['xmlschema'], description: 'XML Schema Definition (XSD).' },
  { id: 'dtd', label: 'DTD', icon: FileCode, tone: 'stone', dataType: 'schema', origin: 'enterprise', importable: true, aliases: ['doctype'], description: 'XML Document Type Definition (DTD).' },
  { id: 'relaxng', label: 'RELAX NG', icon: FileCode, tone: 'amber', dataType: 'schema', origin: 'enterprise', importable: true, aliases: ['rng', 'rnc', 'relaxng-compact'], description: 'RELAX NG grammar — XML (.rng) or compact (.rnc) syntax.' },
  { id: 'shacl', label: 'SHACL shapes', icon: Share2, tone: 'emerald', dataType: 'schema', origin: 'web', importable: true, aliases: ['shacl-shapes'], description: 'W3C SHACL shapes graph (Turtle, RDF/XML or JSON-LD) — node shapes as types, property shapes as fields with cardinality, datatype and value constraints.' },
  { id: 'owl', label: 'OWL / RDFS ontology', icon: Share2, tone: 'violet', dataType: 'schema', origin: 'web', importable: true, aliases: ['rdfs'], description: 'OWL or RDFS ontology (Turtle, RDF/XML or JSON-LD) — classes as types with inheritance, properties as fields; open-world inference is declared, not imported.' },
  { id: 'jsonld', label: 'JSON-LD context', icon: FileJson, tone: 'indigo', dataType: 'schema', origin: 'web', importable: true, aliases: ['json-ld'], description: 'JSON-LD context — terms as property names with their IRIs kept as provenance, coercion and containers as types.' },
  { id: 'asn1', label: 'ASN.1', icon: Binary, tone: 'stone', dataType: 'schema', origin: 'telecom', importable: true, aliases: ['asn'], description: 'ASN.1 data structure definitions.' },
  { id: 'cddl', label: 'CDDL', icon: Binary, tone: 'stone', dataType: 'schema', origin: 'systems', importable: true, aliases: ['rfc8610'], description: 'CDDL (RFC 8610) — the schema language of CBOR, COSE and WebAuthn.' },
  { id: 'arrow', label: 'Apache Arrow', icon: Binary, tone: 'amber', dataType: 'schema', origin: 'data', importable: true, aliases: ['arrow-ipc', 'flight', 'arrow-flight', 'feather'], description: 'Apache Arrow schema — JSON integration form, IPC bytes, or a live Flight endpoint.' },
  { id: 'sql-ddl', label: 'SQL DDL', icon: Database, tone: 'teal', dataType: 'schema', origin: 'data', importable: true, aliases: ['sql', 'ddl', 'postgres', 'mysql', 'sqlserver', 'oracle'], description: 'SQL DDL — a schema script or a migrations directory, across ANSI plus four vendor dialects.' },
  { id: 'cue', label: 'CUE', icon: Braces, tone: 'sky', dataType: 'schema', origin: 'cloud', importable: true, aliases: ['cuelang'], description: 'CUE definitions with their constraints — evaluated by cue export in a sandbox with no network.' },
  { id: 'pkl', label: 'Pkl', icon: Braces, tone: 'violet', dataType: 'schema', origin: 'cloud', importable: true, aliases: ['pkl-lang'], description: 'Pkl classes and type aliases with their type constraints — reflected by pkl eval in a sandbox.' },
  { id: 'dhall', label: 'Dhall', icon: Braces, tone: 'teal', dataType: 'schema', origin: 'cloud', importable: true, aliases: ['dhall-lang'], description: 'Dhall record and union types and schema records — normalized by the Dhall interpreter in a sandbox.' },
  { id: 'lwm2m', label: 'LwM2M / IPSO objects', icon: Cpu, tone: 'cyan', dataType: 'schema', origin: 'systems', importable: true, aliases: ['ipso'], description: 'OMA LwM2M object definitions, IPSO smart objects included — objects as types, resources as fields with units, ranges and mandatory flags, executable resources as operations.' },
  { id: 'matter', label: 'Matter clusters and device types', icon: Lightbulb, tone: 'amber', dataType: 'rpc', origin: 'systems', importable: true, aliases: ['matter-zap'], description: 'Matter cluster and device-type definitions — attributes as fields with access and ranges, commands as request/response operations, events as subscriptions, device types as cluster compositions.' },
  { id: 'opcua-nodeset', label: 'OPC UA NodeSet2', icon: Factory, tone: 'cyan', dataType: 'rpc', origin: 'systems', importable: true, aliases: ['nodeset2', 'opcua'], description: 'OPC UA NodeSet2 information model — object, variable and data types, methods and the reference graph, with namespaces and model versions.' },
  { id: 'pydantic', label: 'Pydantic models', icon: FileCode, tone: 'indigo', dataType: 'schema', origin: 'web', importable: true, aliases: ['pydantic-models'], description: 'Pydantic models read statically — fields, Field constraints, enums and unions; the module is never run.' },
  { id: 'trpc', label: 'tRPC router', icon: Network, tone: 'emerald', dataType: 'rpc', origin: 'web', importable: true, aliases: ['trpc-router'], description: 'tRPC routers — procedures as query, mutation and subscription operations, with Zod inputs and outputs.' },
  { id: 'zod', label: 'Zod schemas', icon: ShieldCheck, tone: 'indigo', dataType: 'schema', origin: 'web', importable: true, aliases: ['zod-schema'], description: 'Zod schemas with their validation constraints — a module evaluated in a sandbox with no network and a time limit.' },
  { id: 'typescript-types', label: 'TypeScript types', icon: FileCode, tone: 'blue', dataType: 'schema', origin: 'web', importable: true, aliases: ['typescript', 'ts', 'dts'], description: 'TypeScript interface, type and enum declarations — a .ts / .d.ts module or a set of modules.' },
  { id: 'dbt', label: 'dbt Project', icon: Database, tone: 'amber', dataType: 'schema', origin: 'data', importable: true, aliases: ['dbt-core', 'dbt-manifest', 'schema.yml'], description: 'dbt project — `schema.yml` model and column definitions, or a compiled `manifest.json`.' },
  { id: 'odcs', label: 'ODCS Data Contract', icon: Database, tone: 'teal', dataType: 'schema', origin: 'data', importable: true, aliases: ['datacontract', 'data-contract', 'bitol'], description: 'Open Data Contract Standard (ODCS v3.x) — the Linux Foundation data-contract YAML.' },
  { id: 'kafka-connect', label: 'Kafka Connect Schema', icon: Database, tone: 'amber', dataType: 'schema', origin: 'data', importable: true, aliases: ['kafkaconnect', 'connect-schema', 'debezium'], description: 'Kafka Connect schema — the struct/logical-type form a Connect pipeline carries.' },
  { id: 'cobolcopybook', label: 'COBOL Copybook', icon: FileCode, tone: 'slate', dataType: 'records', origin: 'mainframe', importable: true, aliases: ['copybook', 'cobol', 'cobol-copybook'], description: 'COBOL copybook record layout.' },
  { id: 'pli', label: 'PL/I structures', icon: FileCode, tone: 'slate', dataType: 'records', origin: 'mainframe', importable: true, aliases: ['pl1', 'pl/i', 'pli-include'], description: 'PL/I DECLARE structures and their %INCLUDE members — each structure as a record with a byte-accurate storage map under stated alignment and encoding assumptions.' },
  { id: 'ims', label: 'IMS DBD and PSB', icon: Database, tone: 'slate', dataType: 'records', origin: 'mainframe', importable: true, aliases: ['ims-dbd', 'ims-psb', 'dbd', 'psb'], description: 'IMS database descriptions (DBD) and program specification blocks (PSB) — the segment hierarchy as nested records with byte-accurate fields, and each program\'s PROCOPT as a declared access profile.' },
  { id: 'natural-ddm', label: 'Natural / ADABAS DDM', icon: Database, tone: 'slate', dataType: 'records', origin: 'mainframe', importable: true, aliases: ['ddm', 'adabas', 'natural'], description: 'Natural DDM listings — an ADABAS file as a record with byte lengths under stated assumptions, multiple-value fields and periodic groups as arrays, and descriptors and superdescriptors as declared key metadata.' },
  { id: 'vsam-idcams', label: 'VSAM cluster definitions', icon: Database, tone: 'slate', dataType: 'records', origin: 'mainframe', importable: true, aliases: ['vsam', 'idcams'], description: 'IDCAMS DEFINE CLUSTER / AIX / PATH commands or a LISTCAT listing — each cluster\'s record envelope (organisation, record size, primary and alternate keys) as a record.' },
  { id: 'cics-bms', label: 'CICS BMS maps', icon: Monitor, tone: 'slate', dataType: 'records', origin: 'mainframe', importable: true, aliases: ['bms', 'cics-map'], description: 'CICS BMS mapsets (DFHMSD / DFHMDI / DFHMDF) and symbolic maps — each 3270 screen as a record whose fields are positioned by row and column.' },

  // ---- Healthcare ----
  { id: 'dicom', label: 'DICOM', icon: HeartPulse, tone: 'red', dataType: 'schema', origin: 'healthcare', importable: true, aliases: ['dcm', 'dicom-json'], description: 'DICOM Part 10 files and DICOM JSON metadata — SOP classes, attributes by tag and VR, sequences and Structured Report content trees. Pixel data is never read.' },
  { id: 'fhir', label: 'FHIR', icon: HeartPulse, tone: 'red', dataType: 'schema', origin: 'healthcare', importable: true, aliases: ['fhirr4', 'structuredefinition'], description: 'HL7 FHIR healthcare resource definition.' },
  { id: 'hl7v2', label: 'HL7 v2', icon: HeartPulse, tone: 'pink', dataType: 'messages', origin: 'healthcare', importable: true, aliases: ['hl7', 'hl7v2x'], description: 'HL7 v2.x healthcare messaging.' },
  { id: 'ncpdp', label: 'NCPDP SCRIPT / Telecom', icon: HeartPulse, tone: 'pink', dataType: 'messages', origin: 'healthcare', importable: true, aliases: ['ncpdp-script', 'ncpdp-telecom'], description: 'NCPDP SCRIPT e-prescribing messages (NewRx, RxFill, RxChangeRequest …) and Telecommunication D.0 pharmacy claims, with each transaction type recorded.' },
  { id: 'hl7v3', label: 'HL7 v3 / CDA', icon: HeartPulse, tone: 'pink', dataType: 'messages', origin: 'healthcare', importable: true, aliases: ['cda', 'c-cda'], description: 'HL7 v3 Clinical Document Architecture (CDA R2) documents — CCD, discharge summary and other C-CDA types, template ids kept as asserted claims.' },

  // ---- Finance / B2B ----
  { id: 'edix12', label: 'EDI X12', icon: FileText, tone: 'orange', dataType: 'messages', origin: 'b2b', importable: true, aliases: ['x12', 'edi'], description: 'ANSI X12 EDI transaction sets.' },
  { id: 'idoc', label: 'SAP IDoc', icon: FileText, tone: 'orange', dataType: 'messages', origin: 'b2b', importable: true, aliases: ['sap-idoc'], description: 'SAP IDocs — flat EDI_DC40/EDI_DD40 files or IDoc XML, with optional segment definitions.' },
  { id: 'swift-mt', label: 'SWIFT MT', icon: FileText, tone: 'orange', dataType: 'messages', origin: 'finance', importable: true, aliases: ['swift', 'mt'], description: 'SWIFT FIN MT103, MT202 (COV), MT940 and MT942 messages, with MT↔MX correspondence notes.' },
  { id: 'edifact', label: 'UN/EDIFACT', icon: FileText, tone: 'orange', dataType: 'messages', origin: 'b2b', importable: true, aliases: ['un-edifact'], description: 'UN/EDIFACT (ISO 9735) interchanges — X12’s rest-of-world twin, with EANCOM and ODETTE/VDA recognised as dialect profiles.' },
  { id: 'tradacoms', label: 'TRADACOMS', icon: FileText, tone: 'orange', dataType: 'messages', origin: 'b2b', importable: true, aliases: ['tradacom'], description: 'TRADACOMS transmissions — UK retail EDI: STX/END envelope, files and MHD/MTR messages, read as a profile on the EDIFACT engine.' },
  { id: 'iso20022', label: 'ISO 20022', icon: Landmark, tone: 'amber', dataType: 'messages', origin: 'finance', importable: true, aliases: ['sepa'], description: 'ISO 20022 financial messaging schema — SEPA pain.001, pain.008 and pacs.008 recognised as the SEPA profile.' },
  { id: 'nacha', label: 'NACHA ACH', icon: Landmark, tone: 'amber', dataType: 'messages', origin: 'finance', importable: true, aliases: ['ach'], description: 'NACHA ACH payment files — fixed-width batches and entries with declared versus observed control totals.' },
  { id: 'iso8583', label: 'ISO 8583', icon: CreditCard, tone: 'orange', dataType: 'messages', origin: 'finance', importable: true, description: 'ISO 8583 card transaction messaging.' },
  { id: 'fix', label: 'FIX', icon: TrendingUp, tone: 'emerald', dataType: 'messages', origin: 'finance', importable: true, aliases: ['fixprotocol'], description: 'FIX financial trading protocol.' },
  { id: 'fix-orchestra', label: 'FIX Orchestra', icon: TrendingUp, tone: 'emerald', dataType: 'messages', origin: 'finance', importable: true, aliases: ['orchestra', 'fixr'], description: 'FIX Orchestra repository: the declared FIX schema — message definitions, code sets, components, groups and presence rules.' },

  // ---- Mainframe ----
  { id: 'zosconnect', label: 'z/OS Connect', icon: Server, tone: 'blue', dataType: 'rest', origin: 'mainframe', importable: true, aliases: ['zos', 'zos-connect'], description: 'z/OS Connect mainframe API.' },
] as const;

/** Ids of the *native* / publishable formats (OpenAPI, Swagger) that route to Projects, not the Catalog. */
export const NATIVE_FORMAT_IDS: ReadonlySet<string> = new Set(
  CATALOG_FORMATS.filter((f) => f.native).map((f) => f.id),
);

/**
 * The *alternative* import formats — every registered format except the native OpenAPI/Swagger pair.
 * These are the formats surfaced by the catalog's supported-formats gallery and its import flow
 * (MFI-23.12); an item imported in any of them lands in the Catalog rather than Projects.
 */
export const ALTERNATIVE_CATALOG_FORMATS: readonly CatalogFormat[] = CATALOG_FORMATS.filter(
  (f) => !f.native,
);

/**
 * The alternative formats that can be **imported into the catalog today** — the ones a
 * server-registered adapter can parse, so the store-raw flow persists them unconverted: gRPC,
 * Protobuf, GraphQL, AsyncAPI, Thrift, Connect RPC, FlatBuffers, Cap'n Proto, WSDL, ASN.1, EDI X12, ONC RPC, CORBA IDL, OData, and FHIR. The catalog gallery lists these as available now.
 */
export const IMPORTABLE_ALTERNATIVE_FORMATS: readonly CatalogFormat[] =
  ALTERNATIVE_CATALOG_FORMATS.filter((f) => f.importable);

/**
 * The alternative formats the registry *recognizes* (so a pill renders and detection can name them)
 * but which have **no catalog importer yet** — HL7 v2, ISO 20022/8583, FIX, and the rest. Listed separately in the gallery as "not yet
 * importable" so support is never over-stated.
 */
export const RECOGNIZED_ALTERNATIVE_FORMATS: readonly CatalogFormat[] =
  ALTERNATIVE_CATALOG_FORMATS.filter((f) => !f.importable);

/** Build the alias→entry lookup once (canonical id plus every declared alias). */
const FORMAT_BY_KEY: ReadonlyMap<string, CatalogFormat> = (() => {
  const map = new Map<string, CatalogFormat>();
  for (const fmt of CATALOG_FORMATS) {
    map.set(fmt.id, fmt);
    for (const alias of fmt.aliases ?? []) map.set(normalizeToken(alias), fmt);
  }
  return map;
})();

/**
 * Resolve a raw `sourceFormat` string to a registered {@link CatalogFormat}.
 *
 * Matching is version-insensitive: `openapi-3.1`, `OpenAPI 3.0` and `openapi` all resolve to the
 * OpenAPI entry. The raw token is also tried with a trailing version segment stripped (so
 * `swagger-2.0` → `swagger`).
 *
 * @param format The raw format string off the item, or null/undefined.
 * @returns The matching registry entry, or `undefined` when the format is empty or unrecognised
 *   (callers render a neutral pill for the unrecognised-but-present case).
 */
export function resolveCatalogFormat(format: string | null | undefined): CatalogFormat | undefined {
  if (!format || !format.trim()) return undefined;
  const key = normalizeToken(format);
  if (FORMAT_BY_KEY.has(key)) return FORMAT_BY_KEY.get(key);
  // Try the leading non-numeric portion, so `openapi30` / `swagger20` match `openapi` / `swagger`.
  const leading = key.replace(/[0-9].*$/, '');
  if (leading && leading !== key && FORMAT_BY_KEY.has(leading)) return FORMAT_BY_KEY.get(leading);
  return undefined;
}

/** gRPC and Protobuf share one import adapter and land as ``sourceFormat: protobuf`` in the catalog. */
const PROTOBUF_FORMAT_FAMILY_ID = 'protobuf';

/**
 * Collapse near-duplicate format ids to a single catalog filter/stats family.
 *
 * gRPC imports persist ``protobuf`` as the canonical format while the registry also exposes a
 * separate ``grpc`` entry — without this, format filtering and search for "gRPC" miss protobuf
 * catalog items.
 */
export function catalogFormatFamilyId(format: string | null | undefined): string | undefined {
  const resolved = resolveCatalogFormat(format);
  if (!resolved) return undefined;
  if (resolved.id === 'grpc' || resolved.id === 'protobuf') return PROTOBUF_FORMAT_FAMILY_ID;
  return resolved.id;
}

/** Human label for a {@link catalogFormatFamilyId} value (used by the format facet). */
export function catalogFormatFamilyLabel(familyId: string): string {
  if (familyId === PROTOBUF_FORMAT_FAMILY_ID) return 'gRPC / Protobuf';
  return resolveCatalogFormat(familyId)?.label ?? familyId;
}

/** Search tokens that should match a catalog format family (labels + common aliases). */
export function catalogFormatSearchTokens(format: string | null | undefined): string[] {
  const resolved = resolveCatalogFormat(format);
  if (!resolved) return [];
  const familyId = catalogFormatFamilyId(format) ?? resolved.id;
  const tokens = new Set<string>([
    resolved.id,
    resolved.label.toLowerCase(),
    catalogFormatFamilyLabel(familyId).toLowerCase(),
  ]);
  if (familyId === PROTOBUF_FORMAT_FAMILY_ID) {
    tokens.add('grpc');
    tokens.add('protobuf');
    tokens.add('proto');
  }
  for (const alias of resolved.aliases ?? []) tokens.add(alias.toLowerCase());
  return [...tokens];
}

/** One format's two trait descriptors, ready to render as pills. */
export interface CatalogFormatTraits {
  /** What documents in this format describe. */
  dataType: CatalogFormatTraitMeta;
  /** The ecosystem they typically come from. */
  origin: CatalogFormatTraitMeta;
}

/**
 * The display metadata for a format's two traits.
 *
 * Takes an entry rather than a raw token because the caller that needs it (the supported-formats
 * gallery) is already iterating the registry. An entry naming a trait value the tables do not carry
 * resolves to `undefined` rather than throwing — the pills are then simply not drawn, which is the
 * same graceful degradation every other resolver here promises.
 *
 * @param fmt The registry entry.
 * @returns Both trait descriptors, or `undefined` when either value is unrecognised.
 */
export function catalogFormatTraits(fmt: CatalogFormat): CatalogFormatTraits | undefined {
  const dataType = CATALOG_FORMAT_DATA_TYPES[fmt.dataType];
  const origin = CATALOG_FORMAT_ORIGINS[fmt.origin];
  if (!dataType || !origin) return undefined;
  return { dataType, origin };
}

// ==================== Protocols (paradigms) ====================

/** A single API paradigm / protocol family (the canonical `ApiParadigm`, plus `agent`). */
export interface CatalogProtocol {
  /** Canonical id (lower-case, alphanumeric). */
  id: string;
  /** Display label (e.g. `REST`, `Data Schema`). */
  label: string;
  /** The lucide icon shown in the pill. */
  icon: LucideIcon;
  /** The pill tint. */
  tone: CatalogPillTone;
  /** Extra normalised aliases that resolve here (the canonical id is always matched). */
  aliases?: readonly string[];
}

/**
 * The protocols a catalog item can declare — the canonical `ApiParadigm` (REST / RPC / event /
 * graph / data-schema) plus `agent` (MCP-style agent surfaces). Unknown protocols degrade to a
 * neutral pill via {@link resolveCatalogProtocol}.
 */
export const CATALOG_PROTOCOLS: readonly CatalogProtocol[] = [
  { id: 'rest', label: 'REST', icon: Network, tone: 'indigo' },
  { id: 'rpc', label: 'RPC', icon: Workflow, tone: 'emerald' },
  { id: 'event', label: 'Event', icon: Radio, tone: 'violet', aliases: ['events', 'messaging'] },
  { id: 'graph', label: 'Graph', icon: Share2, tone: 'pink', aliases: ['graphql'] },
  { id: 'dataschema', label: 'Data Schema', icon: Braces, tone: 'cyan', aliases: ['dataschemas', 'schema', 'data'] },
  { id: 'agent', label: 'Agent', icon: Bot, tone: 'amber', aliases: ['mcp', 'agentic'] },
] as const;

/** Build the alias→entry lookup once (canonical id plus every declared alias). */
const PROTOCOL_BY_KEY: ReadonlyMap<string, CatalogProtocol> = (() => {
  const map = new Map<string, CatalogProtocol>();
  for (const proto of CATALOG_PROTOCOLS) {
    map.set(proto.id, proto);
    for (const alias of proto.aliases ?? []) map.set(normalizeToken(alias), proto);
  }
  return map;
})();

/**
 * Resolve a raw `protocol` / paradigm string to a registered {@link CatalogProtocol}.
 *
 * Matching is punctuation-insensitive, so `data_schema`, `data-schema` and `dataschema` all resolve
 * to the Data Schema entry.
 *
 * @param protocol The raw protocol string off the item, or null/undefined.
 * @returns The matching registry entry, or `undefined` when empty or unrecognised.
 */
export function resolveCatalogProtocol(protocol: string | null | undefined): CatalogProtocol | undefined {
  if (!protocol || !protocol.trim()) return undefined;
  return PROTOCOL_BY_KEY.get(normalizeToken(protocol));
}

// ==================== Source material ====================

/** The input kind a catalog item was imported from (mirrors the REST `InputKind` enum). */
export type CatalogSourceKind = 'file' | 'url' | 'paste' | 'discovery' | 'connector';

/** Display metadata for a source kind: a fallback label and the icon for its input kind. */
export interface CatalogSourceKindMeta {
  kind: CatalogSourceKind;
  /** Label used when the item carries no specific source label. */
  fallbackLabel: string;
  icon: LucideIcon;
}

/**
 * Per-kind icon + fallback label. The discovery kind is the live-introspection case; the connector
 * kind is a catalog connector sync (CDG-1.1, #5952).
 */
export const CATALOG_SOURCE_KIND_META: Readonly<Record<CatalogSourceKind, CatalogSourceKindMeta>> = {
  file: { kind: 'file', fallbackLabel: 'Uploaded file', icon: Upload },
  url: { kind: 'url', fallbackLabel: 'Source URL', icon: Link2 },
  paste: { kind: 'paste', fallbackLabel: 'Pasted content', icon: ClipboardPaste },
  discovery: { kind: 'discovery', fallbackLabel: 'Live discovery', icon: Radar },
  connector: { kind: 'connector', fallbackLabel: 'Catalog API source', icon: Plug },
};

/** A resolved source-material descriptor: an input kind and a human label to show on the badge. */
export interface CatalogSource {
  kind: CatalogSourceKind;
  /** The label to display (file name / URL host / "Live discovery"). */
  label: string;
  /** The full, untruncated source value (file name or URL) for a tooltip; may equal `label`. */
  title: string;
}

/** Normalise a raw input-kind token to a {@link CatalogSourceKind}, or undefined when unknown. */
function normalizeSourceKind(value: string | null | undefined): CatalogSourceKind | undefined {
  if (!value) return undefined;
  const key = normalizeToken(value);
  if (key === 'file' || key === 'upload') return 'file';
  if (key === 'url' || key === 'uri' || key === 'link') return 'url';
  if (key === 'paste' || key === 'clipboard' || key === 'pasted' || key === 'inline') return 'paste';
  if (key === 'discovery' || key === 'livediscovery' || key === 'live' || key === 'endpoint') return 'discovery';
  if (key === 'connector') return 'connector';
  return undefined;
}

/** Reduce a URL to a compact host (+path head) label; returns the raw string if it does not parse. */
function compactUrlLabel(raw: string): string {
  try {
    const u = new URL(raw);
    return u.host + (u.pathname && u.pathname !== '/' ? u.pathname : '');
  } catch {
    return raw;
  }
}

/** The candidate keys, in priority order, that may carry the source label across metadata shapes. */
const SOURCE_LABEL_KEYS = ['sourceLabel', 'source_label', 'sourceUri', 'source_uri', 'sourceUrl', 'source_url', 'fileName', 'file_name', 'filename'] as const;
/** The candidate keys, in priority order, that may carry the input kind across metadata shapes. */
const SOURCE_KIND_KEYS = ['inputKind', 'input_kind', 'sourceKind', 'source_kind'] as const;

/** Read the first present, non-empty string value among `keys` from a loose metadata bag. */
function firstString(bag: Record<string, unknown> | null | undefined, keys: readonly string[]): string | undefined {
  if (!bag) return undefined;
  for (const k of keys) {
    const v = bag[k];
    if (typeof v === 'string' && v.trim()) return v.trim();
  }
  return undefined;
}

/**
 * Derive the source-material descriptor for a catalog item from its loose metadata bags.
 *
 * The import path records source provenance onto the item's `formatMetadata` (preferred) or generic
 * `metadata` (MFI-7.x). This reads the kind (`inputKind`/`input_kind`/…) and a label
 * (`sourceLabel`/`sourceUri`/`fileName`/…) from either bag — tolerating both camelCase and
 * snake_case — and produces a compact, display-ready {@link CatalogSource}. When no kind is
 * recorded it is inferred from the label (a parseable `http(s)` URL → `url`, otherwise `file`).
 *
 * @param formatMetadata The item's `formatMetadata` bag (preferred source of provenance).
 * @param metadata The item's generic `metadata` bag (fallback).
 * @returns The resolved source, or `undefined` when no source material is recorded (badge hidden).
 */
export function resolveCatalogSource(
  formatMetadata: Record<string, unknown> | null | undefined,
  metadata: Record<string, unknown> | null | undefined,
): CatalogSource | undefined {
  const rawLabel = firstString(formatMetadata, SOURCE_LABEL_KEYS) ?? firstString(metadata, SOURCE_LABEL_KEYS);
  const rawKind = firstString(formatMetadata, SOURCE_KIND_KEYS) ?? firstString(metadata, SOURCE_KIND_KEYS);

  let kind = normalizeSourceKind(rawKind);

  // Infer the kind from the label when none was recorded.
  if (!kind) {
    if (!rawLabel) return undefined;
    kind = /^https?:\/\//i.test(rawLabel) ? 'url' : 'file';
  }

  // Discovery and connector syncs without a label still render (each is meaningful on its own).
  if (!rawLabel) {
    if (kind === 'discovery' || kind === 'connector') {
      const meta = CATALOG_SOURCE_KIND_META[kind];
      return { kind, label: meta.fallbackLabel, title: meta.fallbackLabel };
    }
    return undefined;
  }

  const label = kind === 'url' ? compactUrlLabel(rawLabel) : rawLabel;
  return { kind, label, title: rawLabel };
}
