export type Money = { amount: number; currency: string };
export type Slot = { value: any; provenance: "user_stated" | "inferred" | "default"; source?: string; confirmed: boolean; updated_at?: string; derived_from?: string[] | null };
export type TripContext = {
  v: number; session_id: string; revision: number; shared: Record<string, Slot>; flight: Record<string, Slot>;
  hotel: Record<string, Slot>; transfer: Record<string, Slot>; car_rental: Record<string, Slot>;
  activities: Record<string, Slot>; itinerary: Record<string, Slot>;
  results: Record<string, { status: string; stale_reason?: string | null }>;
  selections: Record<string, any>; ground_plan: any; bookings: any[]; pending: any;
};
export type Card = {
  type: string; card_id: string; category?: string; status?: string; source?: string; query_summary?: string;
  options?: any[]; actions?: string[]; notice?: string | null; context_revision?: number;
  days?: any[]; choices?: any[]; state?: string; items?: any[]; total?: Money; quote_id?: string | null;
  booking_id?: string | null; confirmation_code?: string | null; expires_at?: string | null; disclaimer?: string;
  reason?: string;
};
export type Message = {
  message_id: string; role: "user" | "assistant"; text: string; cards?: Card[]; suggestions?: any[];
  created_at?: string; clarification?: { question: string; options?: any[] } | null; intents?: string[];
};
export type SSEEvent = { v: number; turn_id: string; seq: number; type: string; [key: string]: any };
