import api from '@/lib/api';

export interface BinOrder {
  order_id: number;
  order_number: string;
  customer_name: string;
  slots: number;
  status: string;
  ready_to_pack: boolean;
}

export interface BinOverview {
  id: number;
  label: string;
  kind: 'shared' | 'carton';
  capacity: number;
  used: number;
  free: number;
  orders: BinOrder[];
}

export interface BinStats {
  shared_bins: number;
  capacity_units: number;
  used_units: number;
  free_units: number;
  orders_on_floor: number;
  orders_waiting: number;
  cartons_open: number;
}

export const binsService = {
  async getBins(): Promise<BinOverview[]> {
    const response = await api.get('/bins');
    return response.data;
  },

  async getStats(): Promise<BinStats> {
    const response = await api.get('/bins/stats');
    return response.data;
  },

  /** Pull waiting orders onto the floor until the bins are full */
  async admit() {
    const response = await api.post('/bins/admit', {});
    return response.data;
  },

  async releaseBin(orderId: number) {
    const response = await api.post(`/orders/${orderId}/release-bin`, {});
    return response.data;
  },
};
