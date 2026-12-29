'use client';

import { useEffect } from 'react';
import { Outlet } from 'react-router-dom';

export default function PetOverlayLayout() {
  useEffect(() => {
    document.documentElement.style.background = 'transparent';
    document.body.style.background = 'transparent';
    return () => {
      document.documentElement.style.background = '';
      document.body.style.background = '';
    };
  }, []);

  return (
    <div className="h-screen w-screen overflow-hidden bg-transparent">
      <Outlet />
    </div>
  );
}
