import type { McpTool, ModelMessage } from "@/lib/agent/types";

const CHECKOUT = new Set(["confirm_order", "place_order"]);
const PROFILE = /\b(profile|preference|allergen|dietary settings|dietary restrictions|my diet|delivery location|my city|address|change my diet|update my details)\b/i;
const PROFILE_WRITE = /\b(change|update|set|add|remove|edit)\b/i;
const DISCOVERY = /\b(find|search|recommend|restaurant|menu|dish|meal|food|dinner|lunch|breakfast|snack|cuisine|vegetarian|vegan|jain|eggetarian|under ₹?\s*\d|highly rated|near me)\b/i;
const CART = /\b(cart|basket|add (?:it|that|this|one|\w+) to|remove|delete.*(?:cart|item)|change.*quantity|update.*quantity|clear.*cart|budget|spend|order this)\b/i;
const PREVIEW = /\b(preview|estimate (?:the )?(?:order|total|cost)|delivery fee|tax(?:es)?|total cost|checkout total)\b/i;
const ORDER = /\b(track|tracking|order status|latest order|past orders|order history|my orders)\b/i;
const CONTEXTUAL = /\b(it|that|those|there|them|same|first|second|cheapest|which one|what about|and then|also|one more|another|more)\b/i;

function intentNames(text: string, allowFallback: boolean): Set<string> {
  const names = new Set<string>();
  if (PROFILE.test(text)) { names.add("get_profile"); if (PROFILE_WRITE.test(text)) names.add("update_profile"); }
  if (DISCOVERY.test(text)) for (const name of ["search_restaurants", "get_restaurant", "get_restaurant_menu", "get_dish"]) names.add(name);
  if (CART.test(text)) {
    names.add("get_cart");
    if (/\b(add|put)\b/i.test(text)) names.add("add_to_cart");
    if (/\b(update|change|quantity|increase|decrease)\b/i.test(text)) names.add("update_cart_item");
    if (/\b(remove|delete)\b/i.test(text)) names.add("remove_cart_item");
    if (/\b(clear|empty)\b/i.test(text)) names.add("clear_cart");
    if (/\b(budget|spend|limit)\b/i.test(text)) names.add("set_cart_budget");
  }
  if (PREVIEW.test(text)) { names.add("preview_order"); names.add("get_cart"); }
  if (ORDER.test(text)) { names.add("list_orders"); names.add("get_order_status"); }
  if (allowFallback && names.size === 0) return new Set();
  return names;
}

export function selectToolsForIntent(tools: McpTool[], message: string, history: ModelMessage[] = []): McpTool[] {
  const selected = intentNames(message, false);
  if (selected.size === 0 && CONTEXTUAL.test(message)) {
    const recentUsers: string[] = [];
    for (const item of history) if (item.role === "user") recentUsers.push(item.content);
    for (const prior of recentUsers.slice(-3)) for (const name of intentNames(prior, true)) selected.add(name);
    if (/\b(add|put|cart|basket)\b/i.test(message)) { selected.add("get_cart"); selected.add("add_to_cart"); }
  }
  // A compound request may use both discovery and cart tools. Unknown/unclear requests
  // intentionally keep the full safe set so keyword misses cannot block capabilities.
  const useFallback = selected.size === 0;
  return tools.filter(tool => !CHECKOUT.has(tool.name) && (useFallback || selected.has(tool.name)));
}
