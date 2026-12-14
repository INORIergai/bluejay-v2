import './BluejayMotion.css';
import still from '@/assets/bluejay.svg';
import flight from '@/assets/flight.svg?no-inline';
import thinking from '@/assets/thinking.svg?no-inline';

export default function BluejayMotion({ executing = false, size = 26, alt = '' }: {
  executing?: boolean;
  size?: number;
  alt?: string;
}) {
  return (
    <picture className="inline-flex shrink-0" data-motion={executing ? 'flight' : 'hop'}>
      <source media="(prefers-reduced-motion: no-preference)" srcSet={executing ? flight : thinking} />
      <source media="(prefers-reduced-motion: reduce)" srcSet={still} />
      <img src={executing ? flight : thinking} width={size} height={size} alt={alt} />
    </picture>
  );
}
