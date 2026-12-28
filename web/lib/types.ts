// TypeScript mirror of docs/api-contract.md v1 and docs/trip-context.schema.json.
export type Intent =
  | "flight" | "hotel" | "transfer" | "car_rental" | "activities" | "itinerary"
  | "modify_trip" | "confirm_booking" | "cancel_booking" | "chitchat" | "out_of_scope";
export type Provenance = "user_stated" | "inferred" | "default";
export type Category = "flight" | "hotel" | "transfer" | "car_rental" | "activities" | "itinerary";
export type Money = { amount: number; currency: string };

export interface Place {
  name: string;
  country_code?: string | null;
  iata_city?: string | null;
  airports?: string[];
  region?: string | null;
}
export interface Party { adults: number; children: number; child_ages?: number[]; luggage_count?: number | null }
export interface Budget { level?: "budget" | "mid" | "luxury" | null; max_total?: Money | null; scope?: "total_trip" | "per_person" | "per_night" | null; applies_to?: Category[] }
export interface LocationRef { type: "airport" | "address" | "city"; code?: string | null; label: string }

export interface Slot<T = unknown> {
  value: T;
  provenance: Provenance;
  source?: string;
  confirmed: boolean;
  updated_at?: string;
  derived_from?: string[] | null;
}
export interface SharedSlots {
  origin_city?: Slot<Place>; destination_city?: Slot<Place>; extra_destinations?: Slot<Place[]>;
  start_date?: Slot<string>; end_date?: Slot<string>; flexible_dates?: Slot<boolean>;
  party?: Slot<Party>; budget?: Slot<Budget>; trip_style?: Slot<"city" | "road_trip" | "multi_city" | "beach" | "nature" | "business" | "family">;
}
export interface FlightSlots {
  trip_type?: Slot<"round_trip" | "one_way" | "multi_city">;
  cabin?: Slot<"economy" | "premium_economy" | "business" | "first">;
  nonstop_only?: Slot<boolean>; preferred_airlines?: Slot<string[]>;
  departure_time_pref?: Slot<"morning" | "afternoon" | "evening" | "red_eye" | "any">;
  origin_airport?: Slot<string>; destination_airport?: Slot<string>;
}
export interface HotelSlots {
  city?: Slot<Place>; check_in?: Slot<string>; check_out?: Slot<string>; area?: Slot<string>;
  room_type?: Slot<"any" | "single" | "double" | "twin" | "family" | "suite">; room_count?: Slot<number>;
  star_rating_min?: Slot<number>; amenities?: Slot<string[]>;
}
export interface TransferSlots {
  direction?: Slot<"pickup" | "dropoff" | "both">; flight_number?: Slot<string>; airport?: Slot<string>;
  address?: Slot<string>; pickup_time?: Slot<string>;
  vehicle_type?: Slot<"sedan" | "suv" | "van" | "minibus" | "luxury" | "shared_shuttle">;
  passengers?: Slot<number>; luggage_count?: Slot<number>;
}
export interface CarRentalSlots {
  drives?: Slot<boolean>; has_license?: Slot<boolean>; driver_age?: Slot<number>;
  car_class?: Slot<"economy" | "compact" | "midsize" | "fullsize" | "suv" | "minivan" | "luxury" | "convertible">;
  transmission?: Slot<"automatic" | "manual" | "any">;
  pickup_location?: Slot<LocationRef>; pickup_datetime?: Slot<string>;
  dropoff_location?: Slot<LocationRef>; dropoff_datetime?: Slot<string>;
}
export interface ActivitySlots { interests?: Slot<string[]>; pace?: Slot<"relaxed" | "moderate" | "packed">; dates?: Slot<string[]>; kid_friendly?: Slot<boolean> }
export interface ItinerarySlots { pace?: Slot<"relaxed" | "moderate" | "packed">; must_see?: Slot<string[]>; day_count?: Slot<number> }

export interface ResultState {
  status: "none" | "fresh" | "stale" | "error";
  result_id?: string | null; card_id?: string | null; input_hash?: string | null;
  source?: "mock" | "live" | "mock_fallback" | null; valid_from_revision?: number | null;
  stale_reason?: string | null; fetched_at?: string | null;
}
export interface Selection {
  option_id: string; result_id?: string | null;
  status: "selected" | "needs_reconfirm" | "booked"; selected_at_revision: number;
  summary?: string; price?: Money; key_times?: Record<string, string>; key_places?: Record<string, string>;
}
export interface Selections {
  flight?: Selection | null; hotel?: Selection | null; transfer?: Selection[];
  car_rental?: Selection | null; activities?: Selection[];
}
export interface Booking {
  booking_id: string; confirmation_code?: string; status: "confirmed" | "partially_cancelled" | "cancelled" | "failed";
  categories: Category[]; total?: Money; created_at: string; warnings?: string[];
  items?: BookingItem[]; is_simulated?: boolean; card?: BookingCard;
}
export interface GroundPlan {
  mode: "undecided" | "transfer" | "car_rental" | "car_rental_next_day" | "neither";
  mode_provenance?: Provenance; car_trigger?: "none" | "explicit" | "proactive_destination" | "proactive_multi_city" | "offer_choice_family";
  suppression_reason?: "user_declined_driving" | "no_license" | "driver_under_21" | "transit_rich_destination" | null;
  choice_presented_at_revision?: number | null;
}
export interface Pending {
  clarification: { intent?: Intent; missing: string[]; options?: ClarificationOption[]; asked_at_turn?: number; attempts?: number } | null;
  refresh_offer?: { categories: Category[]; reason: string } | null;
  booking_quote_id?: string | null;
}
export interface TripContext {
  v: 1; session_id: string; user_id?: string | null; revision: number; created_at?: string; updated_at?: string; client_timezone?: string | null;
  shared: SharedSlots; flight: FlightSlots; hotel: HotelSlots; transfer: TransferSlots; car_rental: CarRentalSlots;
  activities: ActivitySlots; itinerary: ItinerarySlots;
  results: Partial<Record<Category, ResultState>>; selections: Selections; ground_plan: GroundPlan;
  bookings: Booking[]; pending: Pending;
}

// ---------- Options ----------
export interface FlightSegment { carrier: string; carrier_name: string; flight_number: string; origin: string; destination: string; departure: string; arrival: string; aircraft?: string }
export interface FlightLeg { direction: "outbound" | "return"; origin: string; destination: string; departure: string; arrival: string; duration_minutes: number; stops: number; segments: FlightSegment[] }
export interface FlightOption {
  option_id: string; trip_type: "round_trip" | "one_way" | "multi_city"; total_price: Money; price_per_traveler: Money;
  cabin: string; refundable: boolean; seats_left: number; legs: FlightLeg[]; badges?: string[]; deeplink?: string;
}
export interface HotelOption {
  option_id: string; name: string; star_rating: number; guest_rating: number; review_count: number; area: string; address: string;
  lat?: number | null; lng?: number | null; image_url?: string; room_type: string; price_per_night: Money; total_price: Money;
  nights: number; free_cancellation: boolean; amenities?: string[]; deeplink?: string; badges?: string[];
}
export interface TransferOption {
  option_id: string; direction: "pickup" | "dropoff" | "both"; vehicle_type: string; max_passengers: number; max_bags: number;
  from: LocationRef; to: LocationRef; pickup_time: string; pickup_time_provenance?: Provenance; flight_number?: string | null;
  duration_minutes?: number; price: Money; provider?: string; meet_and_greet?: boolean; free_cancellation_hours?: number; badges?: string[];
}
export interface CarOption {
  option_id: string; vendor: string; car_class: string; model_example: string; seats: number; bags: number; transmission: string;
  fuel_policy?: string; pickup: { location: string; label: string; datetime: string }; dropoff: { location: string; label: string; datetime: string };
  total_price: Money; price_per_day: Money; unlimited_mileage?: boolean; free_cancellation?: boolean; min_driver_age?: number;
  young_driver_fee?: Money | null; deeplink?: string;
}
export interface ActivityOption {
  option_id: string; title: string; category: string; duration_minutes: number; price: Money; rating: number;
  review_count?: number; image_url?: string; location_label?: string; free_cancellation?: boolean; available_dates?: string[]; deeplink?: string;
}
export interface ItineraryItem { time: string; kind: string; ref_option_id: string | null; label: string }
export interface ItineraryDay { date: string; title: string; items: ItineraryItem[] }
export interface GroundChoice {
  choice: "car_rental" | "transfer"; headline: string; from_price: Money; pros?: string[]; cons?: string[];
}
export interface BookingItem { category: Category | "booking"; option_id?: string; title: string; price?: Money; status?: string; reference?: string }

interface CardBase {
  card_id: string; status?: "fresh" | "stale"; source?: "mock" | "live" | "mock_fallback";
  query_summary?: string; context_revision?: number; actions?: string[]; notice?: string | null;
}
export interface FlightCard extends CardBase { type: "flight_card"; category: "flight"; options: FlightOption[] }
export interface HotelCard extends CardBase { type: "hotel_card"; category: "hotel"; options: HotelOption[] }
export interface TransferCard extends CardBase { type: "transfer_card"; category: "transfer"; options: TransferOption[] }
export interface CarCard extends CardBase { type: "car_card"; category: "car_rental"; options: CarOption[] }
export interface ActivityCard extends CardBase { type: "activity_card"; category: "activities"; options: ActivityOption[] }
export interface ItineraryCard extends CardBase { type: "itinerary_card"; category: "itinerary"; days: ItineraryDay[] }
export interface GroundChoiceCard extends CardBase {
  type: "ground_choice_card"; category: "ground"; status: "fresh"; reason: string; choices: GroundChoice[];
}
export interface BookingCard extends CardBase {
  type: "booking_card"; category: "booking"; status?: undefined; state: "quote" | "confirmed" | "cancelled" | "partially_cancelled" | "failed";
  is_simulated: boolean; quote_id?: string | null; booking_id?: string | null; confirmation_code?: string | null;
  items: BookingItem[]; total: Money; expires_at?: string | null; disclaimer: string;
}
export type Card = FlightCard | HotelCard | TransferCard | CarCard | ActivityCard | ItineraryCard | GroundChoiceCard | BookingCard;

export interface ClarificationOption { label: string; value?: string }
export interface Suggestion { label: string; action?: ChatAction }
export type ChatAction =
  | { type: "select_option"; category: Category; option_id: string }
  | { type: "confirm_slot"; path: string }
  | { type: "refresh"; categories?: Category[] }
  | { type: "choose_ground"; choice: "car_rental" | "transfer" | "neither" }
  | { type: "quick_reply"; text: string };
export interface Message {
  message_id: string; role: "user" | "assistant"; text: string; cards?: Card[]; suggestions?: Suggestion[];
  created_at?: string; clarification?: { question: string; options?: ClarificationOption[] } | null; intents?: Intent[];
}

// ---------- SSE events ----------
export type SSEEventType =
  | "ack" | "intent" | "slot_update" | "invalidation" | "clarification" | "agent_status" | "delta"
  | "flight_card" | "hotel_card" | "transfer_card" | "car_card" | "activity_card" | "itinerary_card"
  | "ground_choice_card" | "booking_card" | "suggestions" | "error" | "done";
export interface SSEEvent {
  v: 1; turn_id: string; seq: number; type: SSEEventType;
  message_id?: string; assistant_message_id?: string;
  intents?: Intent[]; primary?: string; confidence?: number; routed_agents?: string[];
  path?: string; old?: Slot | null; new?: Slot | null; context_revision?: number;
  categories?: Category[]; reason?: string; selections_needing_reconfirm?: string[]; bookings_affected?: string[];
  intent?: Intent | "modify_trip"; missing?: string[]; question?: string; options?: ClarificationOption[];
  agent?: string; status?: string; ms?: number;
  text?: string; card?: Card; items?: Suggestion[];
  code?: string; message?: string; retryable?: boolean; finish_reason?: "complete" | "clarify" | "error";
  usage?: { prompt_tokens?: number; completion_tokens?: number };
}

// ---------- REST payloads ----------
export interface ApiErrorEnvelope { v: 1; error: { code: string; message: string; details?: unknown; retryable: boolean } }
export interface HealthResponse { v: 1; status: "ok"; version: string; expedia_mode: "mock" | "live"; llm_mode: "mock" | "live"; db: string; time: string }
export interface CreateSessionRequest { v?: 1; user_id?: string; client_timezone?: string; locale?: string }
export interface CreateSessionResponse { v: 1; session_id: string; created_at: string; trip_context: TripContext; greeting: { message_id: string; role: "assistant"; text: string; suggestions?: Suggestion[] } }
export interface MessagesResponse { v: 1; messages: Message[]; has_more: boolean }
export interface ContextResponse { v: 1; trip_context: TripContext }
export interface PatchContextResponse { v: 1; trip_context: TripContext; changes: { path: string; old: unknown; new: unknown }[]; invalidated: Category[]; follow_up_prompt?: string | null }
export interface BookingQuoteResponse { v: 1; quote_id: string; expires_at: string; items: BookingItem[]; taxes_fees: Money; total: Money; warnings: string[]; card: BookingCard }
export interface BookingResponse { v: 1; booking_id: string; status: string; confirmation_code: string; items: BookingItem[]; total: Money; is_simulated: true; card: BookingCard }
export interface ProfileResponse { v: 1; user_id: string; preferences: Record<string, string | number | boolean | string[]>; updated_at: string }
