/** Each mark's own width/height, and a size per screen so no one of them reads louder than the rest. */
const BRANDS = [
  { file: "audi", name: "Audi", w: 24, h: 8.3, size: "w-[60px] md:w-[92px]" },
  { file: "bmw", name: "BMW", w: 24, h: 24, size: "w-7 md:w-[42px]" },
  { file: "range-rover", name: "Range Rover", w: 191.3, h: 11, size: "w-[94px] md:w-[168px]" },
  { file: "mercedes", name: "Mercedes-Benz", w: 24, h: 24, size: "w-7 md:w-[42px]" },
  { file: "jaguar", name: "Jaguar", w: 24, h: 10.78, size: "w-[64px] md:w-[96px]" },
];

/**
 * A quiet line under the services: the makes whose owners book us, their marks washed to grey.
 * "Owners of" is deliberate - the car makers themselves have not endorsed Blussit.
 *
 * On a phone it's a 3-over-2 pyramid: a 6-column grid with each mark explicitly placed (not
 * flex-wrap, whose second row centres itself independently of the first and drifts out of
 * register with it — the bug this replaced). From a tablet up it is one row.
 *
 * The header here is `fixed`, not `sticky` (it floats over the hero) — it overlaps whatever
 * scrolls to the top of the screen at every scroll position, not only past some threshold. A
 * one-line heading sitting right at the edge of the section above it could come to rest
 * half behind that bar mid-scroll; this keeps real clearance above it instead of pulling it
 * up tight against the services row, so that never happens.
 */
export function TrustedBrands() {
  return (
    <section aria-labelledby="trusted-brands" className="relative pt-7 md:pt-8">
      <div className="container-page">
        <h2 id="trusted-brands" className="text-center text-[13px] font-semibold text-[#7C879B] md:text-[14px]">
          Trusted By Owners Of
        </h2>
        <ul
          className="mx-auto mt-4 grid max-w-[360px] grid-cols-6 items-center justify-items-center gap-y-5 md:mt-5 md:max-w-none md:flex md:flex-nowrap md:justify-center md:gap-x-12 lg:gap-x-16"
        >
          {BRANDS.map((b, i) => (
            <li
              key={b.file}
              className="col-span-2 flex h-9 w-full items-center justify-center md:h-11 md:w-auto"
              style={{ gridColumnStart: [1, 3, 5, 2, 4][i] }}
            >
              <img src={`/img/brands/${b.file}.svg`} alt={b.name} width={b.w} height={b.h} loading="lazy" decoding="async" className={`h-auto opacity-[0.36] ${b.size}`} />
            </li>
          ))}
        </ul>
      </div>
    </section>
  );
}
