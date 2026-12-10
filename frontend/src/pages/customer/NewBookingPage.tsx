import { useLocation, useNavigate, useSearchParams } from "react-router-dom";
import { QuickBookFlow } from "../../components/booking/QuickBookFlow";
import { BookHero } from "../../components/booking/BookHero";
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
 * A wash needs a city we serve: the city box opens until one is chosen.
 * Booking on a plan or booking a past wash again is never stopped (we already
 * wash that car).
 */
export default function NewBookingPage() {
  const { city, isServed, ready } = useCity();
  const [params] = useSearchParams();
  const navigate = useNavigate();
  const location = useLocation();
  // A page opened straight from a link goes home rather than leaving the site.
  const back = () => (location.key !== "default" ? navigate(-1) : navigate("/app"));

  if (!params.has("subscription") && !params.has("repeat")) {
    if (city && !ready) return <Skeleton className="h-64" />;
    if (!city || !isServed(city)) {
      return (
        <>
          <BookHero variant="app" />
          <p className="text-sm text-[#5F6878]">Choose a city we wash in to see slots.</p>
          <CityPicker open onClose={back} onPicked={() => undefined} />
        </>
      );
    }
  }
  return <QuickBookFlow mode="customer" layout="app" />;
}
