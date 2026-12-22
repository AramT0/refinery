import { Item } from "./pricing";

export function Badge({ item }: { item: Item }) {
    return <span className="badge">{item.name}</span>;
}
