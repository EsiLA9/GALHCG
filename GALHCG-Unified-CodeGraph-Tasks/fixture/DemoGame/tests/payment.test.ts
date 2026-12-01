import { canPurchase } from '../src/runtime/purchase';
const options = [{costs:[{resource:'gold',amount:10},{resource:'energy',amount:5}]},{costs:[{resource:'token',amount:1}]}];
console.assert(!canPurchase(options, (r,a) => r === 'gold'));
console.assert(canPurchase(options, (r,a) => r === 'token'));
