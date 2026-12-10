import HomeView from "../views/HomeView";

/** 应用装配入口：P0 只有首页，之后在这里接路由与全局布局。 */
export default function App() {
  return (
    <div className="min-h-screen bg-night-950">
      <HomeView />
    </div>
  );
}
