/**
 * Which nodes of a reference graph are on a cycle (RCU-56, #7860).
 *
 * Tarjan's strongly connected components: every node and edge is looked at once, so the cost is
 * linear in the size of the graph. Walking each simple path instead is factorial in the size of a
 * cycle, which is what used to hang the import wizard on documents whose schemas reference each
 * other.
 *
 * The walk keeps its own stack, so a long chain of references cannot overflow the call stack.
 */

/** One node being visited: its name and how many of its edges have been followed. */
interface Frame {
  name: string;
  nextEdge: number;
}

/**
 * Find every node that can reach itself.
 *
 * @param graph Each node and the nodes it points at. Edges to nodes that are not keys are ignored.
 * @returns The nodes on a cycle (a node that points at itself counts), in the graph's key order.
 */
export function findNodesInCycles(graph: ReadonlyMap<string, readonly string[]>): string[] {
  const order = new Map<string, number>();
  const lowest = new Map<string, number>();
  const onStack = new Set<string>();
  const stack: string[] = [];
  const inCycle = new Set<string>();

  const enter = (name: string): Frame => {
    order.set(name, order.size);
    lowest.set(name, order.get(name)!);
    stack.push(name);
    onStack.add(name);
    return { name, nextEdge: 0 };
  };

  const lower = (name: string, value: number) => {
    if (value < lowest.get(name)!) lowest.set(name, value);
  };

  for (const root of graph.keys()) {
    if (order.has(root)) continue;
    const frames: Frame[] = [enter(root)];
    while (frames.length > 0) {
      const frame = frames[frames.length - 1];
      const edges = graph.get(frame.name)!;
      if (frame.nextEdge < edges.length) {
        const target = edges[frame.nextEdge++];
        if (!graph.has(target)) continue;
        if (target === frame.name) inCycle.add(target);
        if (!order.has(target)) frames.push(enter(target));
        else if (onStack.has(target)) lower(frame.name, order.get(target)!);
        continue;
      }

      frames.pop();
      if (frames.length > 0) lower(frames[frames.length - 1].name, lowest.get(frame.name)!);
      if (lowest.get(frame.name) !== order.get(frame.name)) continue;

      // `frame.name` is the first node reached of its component: everything above it is the rest.
      const component = stack.splice(stack.lastIndexOf(frame.name));
      for (const member of component) onStack.delete(member);
      if (component.length > 1) for (const member of component) inCycle.add(member);
    }
  }

  return Array.from(graph.keys()).filter((name) => inCycle.has(name));
}
