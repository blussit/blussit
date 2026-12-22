import { Link } from "react-router-dom";

/** The Blussit mark with its tagline; tapping it opens the website's front page. */
export function BrandLogo({ className = "" }: { className?: string }) {
  return (
    <Link to="/" aria-label="Blussit home page" className={`flex min-h-10 shrink-0 flex-col justify-center ${className}`}>
      <img src="/img/blussit-logo-480.webp" srcSet="/img/blussit-logo-320.webp 320w, /img/blussit-logo-480.webp 480w" sizes="150px" width={480} height={63} alt="BLUSSIT" className="h-auto w-[150px] max-[359px]:w-[116px]" />
      <span className="mt-1 w-[150px] whitespace-nowrap text-center text-[9px] font-semibold leading-none text-[#0E1A33]/70 max-[359px]:w-[116px] max-[359px]:text-[7px]">
        Premium Car Wash At Your Doorstep
      </span>
    </Link>
  );
}
