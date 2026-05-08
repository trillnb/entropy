"""
DeFi Yield Manager — Phase 3.
Размещает свободные USDC в Aave V3 на Polygon, пока они не нужны для ставок.

Контракты Aave V3 Polygon:
  Pool:  0x794a61358D6845594F94dc1DB02A252b5b4814aD
  USDC:  0x2791Bca1f2de4661ED88A30C99A7a9449Aa84174  (USDC.e bridged)
  aUSDC: определяется из Pool.getReserveData(USDC)

Включается через Config.DEFI_ENABLED = True (Phase 3).
Приватный ключ кошелька задаётся в .env: POLYGON_PRIVATE_KEY
"""
from __future__ import annotations

import asyncio
from typing import Optional

from loguru import logger

from config import Config

# ── Адреса контрактов ──────────────────────────────────────────────────────────

AAVE_V3_POOL      = "0x794a61358D6845594F94dc1DB02A252b5b4814aD"
USDC_POLYGON      = "0x2791Bca1f2de4661ED88A30C99A7a9449Aa84174"  # USDC.e
POLYGON_RPC       = "https://polygon-rpc.com"

# Минимальный ABI Aave V3 Pool — только нужные методы
POOL_ABI = [
    {
        "name": "supply",
        "type": "function",
        "inputs": [
            {"name": "asset", "type": "address"},
            {"name": "amount", "type": "uint256"},
            {"name": "onBehalfOf", "type": "address"},
            {"name": "referralCode", "type": "uint16"},
        ],
        "outputs": [],
        "stateMutability": "nonpayable",
    },
    {
        "name": "withdraw",
        "type": "function",
        "inputs": [
            {"name": "asset", "type": "address"},
            {"name": "amount", "type": "uint256"},
            {"name": "to", "type": "address"},
        ],
        "outputs": [{"name": "", "type": "uint256"}],
        "stateMutability": "nonpayable",
    },
    {
        "name": "getReserveData",
        "type": "function",
        "inputs": [{"name": "asset", "type": "address"}],
        "outputs": [
            {"name": "configuration", "type": "uint256"},
            {"name": "liquidityIndex", "type": "uint128"},
            {"name": "currentLiquidityRate", "type": "uint128"},
            {"name": "variableBorrowIndex", "type": "uint128"},
            {"name": "currentVariableBorrowRate", "type": "uint128"},
            {"name": "currentStableBorrowRate", "type": "uint128"},
            {"name": "lastUpdateTimestamp", "type": "uint40"},
            {"name": "id", "type": "uint16"},
            {"name": "aTokenAddress", "type": "address"},
            {"name": "stableDebtTokenAddress", "type": "address"},
            {"name": "variableDebtTokenAddress", "type": "address"},
            {"name": "interestRateStrategyAddress", "type": "address"},
            {"name": "accruedToTreasury", "type": "uint128"},
            {"name": "unbacked", "type": "uint128"},
            {"name": "isolationModeTotalDebt", "type": "uint128"},
        ],
        "stateMutability": "view",
    },
]

ERC20_ABI = [
    {
        "name": "approve",
        "type": "function",
        "inputs": [
            {"name": "spender", "type": "address"},
            {"name": "amount", "type": "uint256"},
        ],
        "outputs": [{"name": "", "type": "bool"}],
        "stateMutability": "nonpayable",
    },
    {
        "name": "balanceOf",
        "type": "function",
        "inputs": [{"name": "account", "type": "address"}],
        "outputs": [{"name": "", "type": "uint256"}],
        "stateMutability": "view",
    },
    {
        "name": "decimals",
        "type": "function",
        "inputs": [],
        "outputs": [{"name": "", "type": "uint8"}],
        "stateMutability": "view",
    },
]

# RAY = 1e27, используется в Aave для rate-значений
_RAY = 10 ** 27
# Секунд в году
_SECONDS_PER_YEAR = 365 * 24 * 3600


class DeFiYieldManager:
    """
    Управляет свободными USDC через Aave V3 на Polygon.

    Жизненный цикл:
      1. deposit(amount)   — кладём USDC в Aave, получаем aUSDC
      2. get_apy()         — текущая доходность (мониторим > 3%)
      3. withdraw(amount)  — выводим перед ставкой
      4. get_balance()     — сколько в Aave сейчас
    """

    MIN_APY_ALERT = 0.03     # 3% — ниже этого шлём алерт
    USDC_DECIMALS = 6

    def __init__(self):
        self._w3 = None
        self._pool = None
        self._usdc = None
        self._atoken = None
        self._account = None
        self._deposited_usdc: float = 0.0   # локальный счётчик (синхронизируется с on-chain)

    def _ensure_web3(self):
        """Ленивая инициализация web3."""
        if self._w3 is not None:
            return
        if not Config.DEFI_ENABLED:
            raise RuntimeError("DeFi отключён: Config.DEFI_ENABLED = False")
        if not Config.POLYGON_PRIVATE_KEY:
            raise RuntimeError("POLYGON_PRIVATE_KEY не задан в .env")
        try:
            from web3 import Web3
        except ImportError:
            raise RuntimeError("web3 не установлен: pip install web3")

        self._w3 = Web3(Web3.HTTPProvider(POLYGON_RPC))
        if not self._w3.is_connected():
            raise RuntimeError(f"Нет соединения с Polygon RPC: {POLYGON_RPC}")

        self._account = self._w3.eth.account.from_key(Config.POLYGON_PRIVATE_KEY)
        self._pool = self._w3.eth.contract(
            address=Web3.to_checksum_address(AAVE_V3_POOL),
            abi=POOL_ABI,
        )
        self._usdc = self._w3.eth.contract(
            address=Web3.to_checksum_address(USDC_POLYGON),
            abi=ERC20_ABI,
        )
        # Адрес aToken узнаём из Pool
        reserve = self._pool.functions.getReserveData(
            Web3.to_checksum_address(USDC_POLYGON)
        ).call()
        atoken_addr = reserve[8]  # aTokenAddress
        self._atoken = self._w3.eth.contract(
            address=Web3.to_checksum_address(atoken_addr),
            abi=ERC20_ABI,
        )
        logger.info(
            f"DeFi: web3 подключён | кошелёк={self._account.address[:8]}... "
            f"aUSDC={atoken_addr[:8]}..."
        )

    # ── Публичный интерфейс ───────────────────────────────────────────────────

    async def get_apy(self) -> float:
        """Текущий APY Aave V3 USDC на Polygon (0..1)."""
        return await asyncio.get_event_loop().run_in_executor(None, self._get_apy_sync)

    async def get_balance(self) -> float:
        """Баланс aUSDC в USDC (учитывает накопленные проценты)."""
        return await asyncio.get_event_loop().run_in_executor(None, self._get_balance_sync)

    async def get_wallet_usdc(self) -> float:
        """Сколько USDC лежит в кошельке (не в Aave)."""
        return await asyncio.get_event_loop().run_in_executor(None, self._get_wallet_usdc_sync)

    async def deposit(self, amount_usdc: float) -> dict:
        """
        Кладём amount_usdc USDC в Aave V3.
        Сначала approve, потом supply.

        Returns: {"tx_hash": ..., "deposited": amount_usdc, "gas_used": ...}
        """
        if amount_usdc < Config.MIN_IDLE_USDC_FOR_DEFI:
            raise ValueError(
                f"Минимальный депозит {Config.MIN_IDLE_USDC_FOR_DEFI} USDC, "
                f"запрошено {amount_usdc:.2f}"
            )
        logger.info(f"DeFi deposit: {amount_usdc:.2f} USDC → Aave V3")
        return await asyncio.get_event_loop().run_in_executor(
            None, self._deposit_sync, amount_usdc
        )

    async def withdraw(self, amount_usdc: Optional[float] = None) -> dict:
        """
        Выводим USDC из Aave.
        amount_usdc=None → выводим всё (type(uint256).max).

        Returns: {"tx_hash": ..., "withdrawn": ..., "gas_used": ...}
        """
        label = f"{amount_usdc:.2f}" if amount_usdc else "ВСЁ"
        logger.info(f"DeFi withdraw: {label} USDC ← Aave V3")
        return await asyncio.get_event_loop().run_in_executor(
            None, self._withdraw_sync, amount_usdc
        )

    async def estimate_gas(self, operation: str, amount_usdc: float) -> dict:
        """
        Оценка стоимости gas перед транзакцией.

        Returns: {"gas_units": ..., "gas_price_gwei": ..., "cost_matic": ..., "cost_usd": ...}
        """
        return await asyncio.get_event_loop().run_in_executor(
            None, self._estimate_gas_sync, operation, amount_usdc
        )

    async def should_deposit(self, idle_usdc: float) -> bool:
        """Стоит ли депозитить: баланс выше порога и DeFi включён."""
        if not Config.DEFI_ENABLED:
            return False
        if idle_usdc < Config.MIN_IDLE_USDC_FOR_DEFI:
            return False
        apy = await self.get_apy()
        if apy < self.MIN_APY_ALERT:
            logger.warning(f"DeFi: APY={apy:.2%} < {self.MIN_APY_ALERT:.0%} — депозит нецелесообразен")
            return False
        return True

    async def check_apy_alert(self) -> Optional[str]:
        """Возвращает текст алерта если APY упал ниже порога, иначе None."""
        try:
            apy = await self.get_apy()
            if apy < self.MIN_APY_ALERT:
                return (
                    f"⚠️ Aave V3 USDC APY упал до {apy:.2%} "
                    f"(порог {self.MIN_APY_ALERT:.0%}). "
                    f"Рассмотри вывод средств."
                )
        except Exception as e:
            logger.warning(f"DeFi APY check error: {e}")
        return None

    # ── Синхронные методы (запускаются в executor) ────────────────────────────

    def _get_apy_sync(self) -> float:
        self._ensure_web3()
        from web3 import Web3
        reserve = self._pool.functions.getReserveData(
            Web3.to_checksum_address(USDC_POLYGON)
        ).call()
        liquidity_rate = reserve[2]  # currentLiquidityRate (RAY)
        # APY = (1 + rate/RAY/seconds_per_year)^seconds_per_year - 1
        # Упрощённая формула: rate/RAY (линейная апроксимация, достаточно для мониторинга)
        apy = liquidity_rate / _RAY
        logger.debug(f"DeFi APY USDC: {apy:.2%}")
        return apy

    def _get_balance_sync(self) -> float:
        self._ensure_web3()
        raw = self._atoken.functions.balanceOf(self._account.address).call()
        balance = raw / (10 ** self.USDC_DECIMALS)
        logger.debug(f"DeFi aUSDC balance: {balance:.2f}")
        return balance

    def _get_wallet_usdc_sync(self) -> float:
        self._ensure_web3()
        raw = self._usdc.functions.balanceOf(self._account.address).call()
        return raw / (10 ** self.USDC_DECIMALS)

    def _deposit_sync(self, amount_usdc: float) -> dict:
        self._ensure_web3()
        amount_raw = int(amount_usdc * 10 ** self.USDC_DECIMALS)
        address = self._account.address

        # 1. Approve USDC → Pool
        gas_approve = self._estimate_gas_sync("approve", amount_usdc)
        logger.info(f"DeFi approve: ~{gas_approve['cost_matic']:.4f} MATIC")
        approve_tx = self._usdc.functions.approve(
            self._pool.address, amount_raw
        ).build_transaction({
            "from": address,
            "nonce": self._w3.eth.get_transaction_count(address),
            "gas": gas_approve["gas_units"],
            "gasPrice": self._w3.eth.gas_price,
        })
        signed = self._w3.eth.account.sign_transaction(approve_tx, Config.POLYGON_PRIVATE_KEY)
        tx_hash = self._w3.eth.send_raw_transaction(signed.raw_transaction)
        self._w3.eth.wait_for_transaction_receipt(tx_hash)
        logger.debug(f"DeFi approve tx: {tx_hash.hex()}")

        # 2. Supply → Aave Pool
        gas_supply = self._estimate_gas_sync("supply", amount_usdc)
        logger.info(f"DeFi supply: ~{gas_supply['cost_matic']:.4f} MATIC")
        supply_tx = self._pool.functions.supply(
            self._w3.to_checksum_address(USDC_POLYGON),
            amount_raw,
            address,
            0,  # referralCode
        ).build_transaction({
            "from": address,
            "nonce": self._w3.eth.get_transaction_count(address),
            "gas": gas_supply["gas_units"],
            "gasPrice": self._w3.eth.gas_price,
        })
        signed2 = self._w3.eth.account.sign_transaction(supply_tx, Config.POLYGON_PRIVATE_KEY)
        tx_hash2 = self._w3.eth.send_raw_transaction(signed2.raw_transaction)
        receipt = self._w3.eth.wait_for_transaction_receipt(tx_hash2)

        self._deposited_usdc += amount_usdc
        result = {
            "tx_hash": tx_hash2.hex(),
            "deposited": amount_usdc,
            "gas_used": receipt["gasUsed"],
        }
        logger.info(f"DeFi deposit OK: {result}")
        return result

    def _withdraw_sync(self, amount_usdc: Optional[float]) -> dict:
        self._ensure_web3()
        # type(uint256).max = вывести всё
        amount_raw = (
            2 ** 256 - 1 if amount_usdc is None
            else int(amount_usdc * 10 ** self.USDC_DECIMALS)
        )
        address = self._account.address

        gas_info = self._estimate_gas_sync("withdraw", amount_usdc or self._deposited_usdc)
        logger.info(f"DeFi withdraw: ~{gas_info['cost_matic']:.4f} MATIC")

        withdraw_tx = self._pool.functions.withdraw(
            self._w3.to_checksum_address(USDC_POLYGON),
            amount_raw,
            address,
        ).build_transaction({
            "from": address,
            "nonce": self._w3.eth.get_transaction_count(address),
            "gas": gas_info["gas_units"],
            "gasPrice": self._w3.eth.gas_price,
        })
        signed = self._w3.eth.account.sign_transaction(withdraw_tx, Config.POLYGON_PRIVATE_KEY)
        tx_hash = self._w3.eth.send_raw_transaction(signed.raw_transaction)
        receipt = self._w3.eth.wait_for_transaction_receipt(tx_hash)

        withdrawn = amount_usdc or self._deposited_usdc
        self._deposited_usdc = max(0.0, self._deposited_usdc - withdrawn)
        result = {
            "tx_hash": tx_hash.hex(),
            "withdrawn": withdrawn,
            "gas_used": receipt["gasUsed"],
        }
        logger.info(f"DeFi withdraw OK: {result}")
        return result

    def _estimate_gas_sync(self, operation: str, amount_usdc: float) -> dict:
        """Gas estimation по типовым значениям Polygon + текущий gas price."""
        self._ensure_web3()
        # Типовые лимиты газа для Aave V3 на Polygon
        gas_limits = {
            "approve": 50_000,
            "supply":  200_000,
            "withdraw": 200_000,
        }
        gas_units = gas_limits.get(operation, 200_000)
        gas_price_wei = self._w3.eth.gas_price
        gas_price_gwei = gas_price_wei / 1e9
        cost_matic = gas_units * gas_price_wei / 1e18
        # Цена MATIC ≈ $0.5 (приблизительно, для оценки)
        cost_usd = cost_matic * 0.5
        return {
            "operation": operation,
            "amount_usdc": amount_usdc,
            "gas_units": gas_units,
            "gas_price_gwei": round(gas_price_gwei, 2),
            "cost_matic": round(cost_matic, 6),
            "cost_usd": round(cost_usd, 4),
        }

    def to_state_dict(self) -> dict:
        return {"aave_deposited_usdc": round(self._deposited_usdc, 2)}

    def from_state_dict(self, data: dict):
        self._deposited_usdc = data.get("aave_deposited_usdc", 0.0)
