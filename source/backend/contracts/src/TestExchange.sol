// SPDX-License-Identifier: MIT
pragma solidity 0.8.24;

// TEST ONLY: the swap exchange on the local Anvil chain (chain 31337).
// app/exchange_setup.py deploys it from the bytecode exported to
// app/chains/test_exchange_build.json and seeds one token/ETH pool per
// TestToken; its address is the "exchange" in app/chains/31337.json. Never
// deployed anywhere else.

interface IERC20 {
    function transfer(address to, uint256 value) external returns (bool);
    function transferFrom(address from, address to, uint256 value) external returns (bool);
}

/// A small constant-product exchange.
///
/// Its swap functions have the same signatures and the same `path` rules as Uniswap V2's
/// Router02, so the backend builds and decodes the same calldata for this contract as for a
/// real V2 router:
///   swapExactETHForTokens(amountOutMin, [WETH, token], to, deadline)          payable
///   swapExactTokensForETH(amountIn, amountOutMin, [token, WETH], to, deadline)
///   swapExactTokensForTokens(amountIn, amountOutMin, [tokenA, WETH, tokenB], to, deadline)
///   getAmountsOut(amountIn, path)
///
/// Differences from Uniswap V2: every pool is token/ETH and lives inside this contract (no
/// factory, no pair contracts, no WETH token). WETH() returns this contract's own address and
/// only marks "ETH" inside a path. Only the deployer can add liquidity. 0.3% fee, as in V2.
contract TestExchange {
    address public immutable owner;

    mapping(address => uint256) public reserveToken; // token -> token reserve
    mapping(address => uint256) public reserveETH;   // token -> ETH reserve

    event LiquidityAdded(address indexed token, uint256 amountToken, uint256 amountETH);
    /// ETH appears as address(0). The backend reads amountOut from this event to
    /// show what a confirmed swap paid out.
    event Swap(address indexed sender, address indexed tokenIn, address indexed tokenOut,
               uint256 amountIn, uint256 amountOut, address to);

    constructor() {
        owner = msg.sender;
    }

    /// The "ETH" marker used in paths (a real V2 router returns the WETH token here).
    function WETH() public view returns (address) {
        return address(this);
    }

    /// Seed a token/ETH pool. The tokens must be approved to this contract first.
    function addLiquidity(address token, uint256 amountToken) external payable {
        require(msg.sender == owner, "only the owner adds liquidity");
        require(token != address(this) && amountToken > 0 && msg.value > 0, "bad liquidity");
        require(IERC20(token).transferFrom(msg.sender, address(this), amountToken), "transfer failed");
        reserveToken[token] += amountToken;
        reserveETH[token] += msg.value;
        emit LiquidityAdded(token, amountToken, msg.value);
    }

    // ── quotes ─────────────────────────────────────────────────────────────

    function getAmountOut(uint256 amountIn, uint256 reserveIn, uint256 reserveOut) public pure returns (uint256) {
        require(amountIn > 0, "INSUFFICIENT_INPUT_AMOUNT");
        require(reserveIn > 0 && reserveOut > 0, "INSUFFICIENT_LIQUIDITY");
        uint256 withFee = amountIn * 997;
        return (withFee * reserveOut) / (reserveIn * 1000 + withFee);
    }

    function getAmountsOut(uint256 amountIn, address[] calldata path) public view returns (uint256[] memory amounts) {
        require(path.length == 2 || path.length == 3, "INVALID_PATH");
        amounts = new uint256[](path.length);
        amounts[0] = amountIn;
        for (uint256 i = 0; i + 1 < path.length; i++) {
            (uint256 rIn, uint256 rOut) = _reserves(path[i], path[i + 1]);
            amounts[i + 1] = getAmountOut(amounts[i], rIn, rOut);
        }
    }

    function _reserves(address a, address b) internal view returns (uint256 rIn, uint256 rOut) {
        address weth = address(this);
        if (a == weth && b != weth) return (reserveETH[b], reserveToken[b]);
        if (b == weth && a != weth) return (reserveToken[a], reserveETH[a]);
        revert("INVALID_PATH");
    }

    // ── swaps (Uniswap V2 Router02 signatures) ─────────────────────────────

    modifier ensure(uint256 deadline) {
        require(deadline >= block.timestamp, "EXPIRED");
        _;
    }

    function swapExactETHForTokens(uint256 amountOutMin, address[] calldata path, address to, uint256 deadline)
        external payable ensure(deadline) returns (uint256[] memory amounts)
    {
        require(path.length == 2 && path[0] == address(this), "INVALID_PATH");
        amounts = getAmountsOut(msg.value, path);
        require(amounts[1] >= amountOutMin, "INSUFFICIENT_OUTPUT_AMOUNT");
        address token = path[1];
        reserveETH[token] += msg.value;
        reserveToken[token] -= amounts[1];
        require(IERC20(token).transfer(to, amounts[1]), "transfer failed");
        emit Swap(msg.sender, address(0), token, msg.value, amounts[1], to);
    }

    function swapExactTokensForETH(uint256 amountIn, uint256 amountOutMin, address[] calldata path, address to,
                                   uint256 deadline) external ensure(deadline) returns (uint256[] memory amounts)
    {
        require(path.length == 2 && path[1] == address(this), "INVALID_PATH");
        amounts = getAmountsOut(amountIn, path);
        require(amounts[1] >= amountOutMin, "INSUFFICIENT_OUTPUT_AMOUNT");
        address token = path[0];
        require(IERC20(token).transferFrom(msg.sender, address(this), amountIn), "transfer failed");
        reserveToken[token] += amountIn;
        reserveETH[token] -= amounts[1];
        (bool ok,) = to.call{value: amounts[1]}("");
        require(ok, "ETH transfer failed");
        emit Swap(msg.sender, token, address(0), amountIn, amounts[1], to);
    }

    function swapExactTokensForTokens(uint256 amountIn, uint256 amountOutMin, address[] calldata path, address to,
                                      uint256 deadline) external ensure(deadline) returns (uint256[] memory amounts)
    {
        require(path.length == 3 && path[1] == address(this) && path[0] != path[2], "INVALID_PATH");
        amounts = getAmountsOut(amountIn, path);
        require(amounts[2] >= amountOutMin, "INSUFFICIENT_OUTPUT_AMOUNT");
        address tokenIn = path[0];
        address tokenOut = path[2];
        require(IERC20(tokenIn).transferFrom(msg.sender, address(this), amountIn), "transfer failed");
        reserveToken[tokenIn] += amountIn;
        reserveETH[tokenIn] -= amounts[1];
        reserveETH[tokenOut] += amounts[1];
        reserveToken[tokenOut] -= amounts[2];
        require(IERC20(tokenOut).transfer(to, amounts[2]), "transfer failed");
        emit Swap(msg.sender, tokenIn, tokenOut, amountIn, amounts[2], to);
    }
}
