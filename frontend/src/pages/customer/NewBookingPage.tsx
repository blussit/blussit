import { useNavigate, useSearchParams } from "react-router-dom";
import { QuickBookFlow } from "../../components/booking/QuickBookFlow";
import { BookHero } from "../../components/booking/BookHero";
import { CityComingSoon } from "../../components/customer/city/CityComingSoon";
import { CityPicker } from "../../components/customer/city/CityPicker";
import { useCity } from "../../components/customer/city/useCity";
import { Skeleton } from "../../components/customer/ui";

/**
 * /app/book — the same booking page as /book, framed by the customer
 * portal: name, phone and saved addresses prefilled, any matching pass
 * applied by the server. Deep links: ?service=<slug>, ?subscription=<id>
 * (book with a plan), ?repeat=<bookingId> ("book again"), ?type=<vehicleTypeId>
 * (that car type preselected).
 *
 * A wash needs a city: it is asked for here the first time, and a city
 * without washes gets the "coming soon" screen. Booking on a plan or booking
 * a past wash again is never stopped (we already wash that car).
 */
export default function NewBookingPage() {
  const { city, isServed, ready } = useCity();
  const [params] = useSearchParams();
  const navigate = useNavigate();
  const back = () => (window.history.length > 1 ? navigate(-1) : navigate("/app"));
  const known = params.has("subscription") || params.has("repeat");

  if (!known && !city) {
    return (
      <>
        <BookHero variant="app" />
        <p className="text-sm text-[#5F6878]">Tell us your city to see washes near you.</p>
        <CityPicker open onClose={back} onPicked={() => undefined} />
      </>
    );
  }
  if (!known && !ready) return <Skeleton className="h-64" />;
  if (!known && !isServed(city)) return <CityComingSoon city={city} onBack={back} />;
  return <QuickBookFlow mode="customer" layout="app" />;
}
