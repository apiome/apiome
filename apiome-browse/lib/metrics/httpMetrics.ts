/**
 * Re-export of the request metrics shared with apiome-ui (OPS-1.3, #8174).
 *
 * The names, labels, buckets and the private metrics server live in `apiome-ui/lib/metrics/http-metrics.ts`,
 * so Browse, apiome-ui and the designer publish the same metrics, which one query covers. This file is a
 * re-export and never a fork: nothing may be added here.
 */

export * from '../../../apiome-ui/lib/metrics/http-metrics';
