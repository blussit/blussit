/** Each mark's own width/height, and a size per screen so no one of them reads louder than the rest. */
const BRANDS = [
  { file: "audi", name: "Audi", w: 24, h: 8.3, size: "w-[66px] md:w-[92px]" },
  { file: "bmw", name: "BMW", w: 24, h: 24, size: "w-8 md:w-[42px]" },
  { file: "range-rover", name: "Range Rover", w: 191.3, h: 11, size: "w-[104px] md:w-[168px]" },
  { file: "mercedes", name: "Mercedes-Benz", w: 24, h: 24, size: "w-8 md:w-[42px]" },
  { file: "jaguar", name: "Jaguar", w: 24, h: 10.78, size: "w-[70px] md:w-[96px]" },
];

/**
 * A quiet line under the services: the makes whose owners book us, their marks washed to grey.
 * "Owners of" is deliberate - the car makers themselves have not endorsed Blussit.
 * On a phone it sits three over two; from a tablet up it is one row.
 */
export function TrustedBrands() {
  return (
    // Pulled up into the services row's spare space, so the gap matches the ones below.
    <section aria-labelledby="trusted-brands" className="relative -mt-2 md:-mt-3">
      <div className="container-page">
        <h2 id="trusted-brands" className="text-center text-[13px] font-semibold text-[#7C879B] md:text-[14px]">
          Trusted By Owners Of
        </h2>
        <ul className="mx-auto mt-4 flex max-w-[380px] flex-wrap items-center justify-center gap-y-3 md:max-w-none md:flex-nowrap md:gap-x-12 lg:gap-x-16">
          {BRANDS.map((b) => (
            <li key={b.file} className="flex h-9 basis-1/3 items-center justify-center md:h-11 md:basis-auto">
              <img src={`/img/brands/${b.file}.svg`} alt={b.name} width={b.w} height={b.h} loading="lazy" decoding="async" className={`h-auto opacity-[0.36] ${b.size}`} />
            </li>
          ))}
        </ul>
      </div>
    </section>
  );
}
